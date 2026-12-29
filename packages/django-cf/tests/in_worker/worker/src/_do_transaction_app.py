# pyright: reportMissingImports=false

import contextlib

import js
from _do_orm_app import DO_ALIAS, DO_TABLE, DoOrmRecord
from django.db import NotSupportedError, connections, models, transaction
from django.http import JsonResponse
from django.urls import path
from pyodide.ffi import run_sync


def _sleep(ms):
    run_sync(js.scheduler.wait(ms))


def _add(value):
    DoOrmRecord.objects.using(DO_ALIAS).create(value=value, weight=0)


def _values():
    records = DoOrmRecord.objects.using(DO_ALIAS).order_by("pk")
    return list(records.values_list("value", flat=True))


def _atomic():
    return transaction.atomic(using=DO_ALIAS)


def values_view(request):
    return JsonResponse({"values": _values()})


def commit_view(request):
    fired = []
    with _atomic():
        _add("kept")
        transaction.on_commit(lambda: fired.append("commit"), using=DO_ALIAS)
        before_commit = list(fired)
    return JsonResponse(
        {"values": _values(), "before_commit": before_commit, "fired": fired}
    )


def rollback_view(request):
    _add("before")
    with contextlib.suppress(RuntimeError), _atomic():
        _add("undone")
        with _atomic():
            _add("undone with the outer block")
        inside = _values()
        raise RuntimeError
    return JsonResponse({"values": _values(), "inside": inside})


def nested_rollback_view(request):
    with _atomic():
        _add("before")
        with contextlib.suppress(RuntimeError), _atomic():
            _add("undone")
            with _atomic():
                _add("undone too")
            raise RuntimeError
        _add("after")
    return JsonResponse({"values": _values()})


def savepoint_view(request):
    with _atomic():
        _add("kept")
        sid = transaction.savepoint(using=DO_ALIAS)
        _add("undone")
        transaction.savepoint(using=DO_ALIAS)
        _add("undone too")
        transaction.savepoint_rollback(sid, using=DO_ALIAS)
        _add("undone again")
        transaction.savepoint_rollback(sid, using=DO_ALIAS)
        _add("kept too")
        transaction.savepoint_commit(sid, using=DO_ALIAS)
    return JsonResponse({"values": _values()})


def schema_rollback_view(request):
    connection = connections[DO_ALIAS]
    note = models.TextField(null=True)
    note.set_attributes_from_name("note")
    with (
        contextlib.suppress(RuntimeError),
        connection.schema_editor(atomic=True) as editor,
    ):
        editor.add_field(DoOrmRecord, note)
        raise RuntimeError
    with connection.cursor() as cursor:
        columns = connection.introspection.get_table_description(cursor, DO_TABLE)
    return JsonResponse({"columns": [column.name for column in columns]})


def autocommit_off_view(request):
    try:
        transaction.set_autocommit(False, using=DO_ALIAS)
    except NotSupportedError as e:
        error = str(e)
    return JsonResponse(
        {"error": error, "autocommit": transaction.get_autocommit(using=DO_ALIAS)}
    )


def slow_autocommit_view(request):
    _add("committed")
    _sleep(400)
    return JsonResponse({"values": _values()})


def slow_rollback_view(request):
    with contextlib.suppress(RuntimeError), _atomic():
        _add("uncommitted")
        _sleep(400)
        raise RuntimeError
    return JsonResponse({"values": _values()})


def sleep_then_read_view(request):
    _sleep(150)
    return JsonResponse({"values": _values()})


def increment_view(request):
    with _atomic():
        record, _ = DoOrmRecord.objects.using(DO_ALIAS).get_or_create(
            value="counter", defaults={"weight": 0}
        )
        _sleep(20)
        record.weight += 1
        record.save(using=DO_ALIAS)
    return JsonResponse({"weight": record.weight})


urlpatterns = [
    path("do/transaction/values/", values_view),
    path("do/transaction/commit/", commit_view),
    path("do/transaction/rollback/", rollback_view),
    path("do/transaction/nested-rollback/", nested_rollback_view),
    path("do/transaction/savepoint/", savepoint_view),
    path("do/transaction/schema-rollback/", schema_rollback_view),
    path("do/transaction/autocommit-off/", autocommit_off_view),
    path("do/transaction/slow-autocommit/", slow_autocommit_view),
    path("do/transaction/slow-rollback/", slow_rollback_view),
    path("do/transaction/sleep-then-read/", sleep_then_read_view),
    path("do/transaction/increment/", increment_view),
]
