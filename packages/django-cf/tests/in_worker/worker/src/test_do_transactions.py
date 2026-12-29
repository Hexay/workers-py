"""``transaction.atomic()`` on Durable Objects, through WSGI requests to real objects."""

# pyright: reportMissingImports=false

import asyncio
from uuid import uuid4

import pytest
from _wsgi_client import read_json


class Client:
    """Sends requests to one Durable Object, which has its own empty table."""

    def __init__(self, stub):
        self.stub = stub

    async def get(self, view):
        response = await self.stub.fetch(f"http://do/do/transaction/{view}/")
        assert response.status == 200
        return await read_json(response)


async def _new_client(env):
    namespace = env.DO_STORAGE
    stub = namespace.get(namespace.idFromName(f"transaction-{uuid4()}"))
    await stub.create_orm_table()
    return Client(stub)


@pytest.mark.asyncio
async def test_commit(env):
    client = await _new_client(env)
    assert await client.get("commit") == {
        "values": ["kept"],
        "before_commit": [],
        "fired": ["commit"],
    }


@pytest.mark.asyncio
async def test_rollback(env):
    client = await _new_client(env)
    assert await client.get("rollback") == {
        "values": ["before"],
        "inside": ["before", "undone", "undone with the outer block"],
    }


@pytest.mark.asyncio
async def test_nested_rollback_keeps_the_outer_block(env):
    client = await _new_client(env)
    assert await client.get("nested-rollback") == {"values": ["before", "after"]}


@pytest.mark.asyncio
async def test_savepoint_can_be_rolled_back_to_twice(env):
    client = await _new_client(env)
    assert await client.get("savepoint") == {"values": ["kept", "kept too"]}


@pytest.mark.asyncio
async def test_schema_change_rolls_back(env):
    client = await _new_client(env)
    assert await client.get("schema-rollback") == {"columns": ["id", "value", "weight"]}


@pytest.mark.asyncio
async def test_turning_autocommit_off_is_refused(env):
    client = await _new_client(env)
    payload = await client.get("autocommit-off")
    assert "transaction.atomic()" in payload["error"]
    assert payload["autocommit"] is True


@pytest.mark.asyncio
async def test_requests_never_see_uncommitted_writes(env):
    # Without a transaction the second request runs, and sees the write, while the first sleeps.
    client = await _new_client(env)
    slow = asyncio.ensure_future(client.get("slow-autocommit"))
    await asyncio.sleep(0.1)
    assert await client.get("values") == {"values": ["committed"]}
    assert not slow.done()
    await slow

    client = await _new_client(env)
    in_flight = asyncio.ensure_future(client.get("sleep-then-read"))
    await asyncio.sleep(0.05)
    slow = asyncio.ensure_future(client.get("slow-rollback"))
    await asyncio.sleep(0.05)
    assert await client.get("values") == {"values": []}
    assert await in_flight == {"values": []}
    assert await slow == {"values": []}


@pytest.mark.asyncio
async def test_overlapping_updates_are_not_lost(env):
    client = await _new_client(env)
    results = await asyncio.gather(*(client.get("increment") for _ in range(10)))
    assert sorted(result["weight"] for result in results) == list(range(1, 11))


@pytest.mark.asyncio
async def test_transaction_does_not_affect_other_objects(env):
    first, second = await _new_client(env), await _new_client(env)
    slow = asyncio.ensure_future(first.get("slow-rollback"))
    await asyncio.sleep(0.1)
    assert (await second.get("commit"))["values"] == ["kept"]
    assert not slow.done()
    assert await slow == {"values": []}
    assert await second.get("values") == {"values": ["kept"]}
