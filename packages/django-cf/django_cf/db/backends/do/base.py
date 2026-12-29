from django.db import NotSupportedError, OperationalError

from ...base_engine import CFDatabaseFeatures, CFDatabaseWrapper, CFResult
from .storage import get_storage
from .transaction import SUPPORTS_TRANSACTIONS, StorageTransaction


class DatabaseFeatures(CFDatabaseFeatures):
    supports_transactions = SUPPORTS_TRANSACTIONS
    uses_savepoints = SUPPORTS_TRANSACTIONS
    can_release_savepoints = SUPPORTS_TRANSACTIONS
    can_rollback_ddl = SUPPORTS_TRANSACTIONS


class DatabaseWrapper(CFDatabaseWrapper):
    vendor = "cloudflare_durable_objects"
    display_name = "DO"
    binding: str
    features_class = DatabaseFeatures

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # The open transaction, under None, followed by its savepoints.
        self._transactions = {}

    def get_connection_params(self):
        return {}

    def process_query(self, query, params=None):
        if params is None:
            query = query.replace("%s", "?")
        else:
            new_params = []
            for param in params:
                if param is None:
                    query = query.replace("%s", "null", 1)
                else:
                    new_params.append(param)
                    query = query.replace("%s", "?", 1)

            params = new_params

        if self.cursor()._defer_foreign_keys:
            return f"""
            PRAGMA defer_foreign_keys = on

            {query}

            PRAGMA defer_foreign_keys = off
            """

        return query, params

    def run_query(self, query, params=None) -> CFResult:
        proc_query, params = self.process_query(query, params)

        db = get_storage().sql

        if params:
            stmt = db.exec(proc_query, *params)
        else:
            stmt = db.exec(proc_query)

        response = stmt.raw().toArray()
        result = CFResult.from_object(
            query, params, response, stmt.rowsRead, stmt.rowsWritten
        )

        return result

    def _begin(self, sid=None):
        self._transactions[sid] = StorageTransaction(get_storage())

    def _end(self, commit, sid=None):
        if sid not in self._transactions:
            raise OperationalError(f"no such savepoint: {sid}")
        while sid in self._transactions:
            _, txn = self._transactions.popitem()
            txn.end(commit)

    def _set_autocommit(self, autocommit):
        if not autocommit and self.features.supports_transactions:
            raise NotSupportedError(
                "Durable Objects cannot turn autocommit off. Use transaction.atomic()."
            )

    def _start_transaction_under_autocommit(self):
        if self.features.supports_transactions:
            self._begin()

    def _commit(self):
        if self._transactions:
            self._end(commit=True)

    def _rollback(self):
        if self._transactions:
            self._end(commit=False)

    def _savepoint_allowed(self):
        return self.features.uses_savepoints and self.in_atomic_block

    def _savepoint(self, sid):
        self._begin(sid)

    def _savepoint_commit(self, sid):
        self._end(commit=True, sid=sid)

    def _savepoint_rollback(self, sid):
        self._end(commit=False, sid=sid)
        # Rolling back to a savepoint keeps it, and Django releases it afterwards.
        self._begin(sid)
