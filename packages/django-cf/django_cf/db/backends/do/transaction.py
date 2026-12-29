from django.db import OperationalError
from pyodide.ffi import JsException, create_proxy, to_js

try:
    from pyodide.ffi import run_sync
except ImportError:
    # Python 3.12 Workers cannot block on a promise.
    run_sync = None

SUPPORTS_TRANSACTIONS = run_sync is not None


def _wait(promise):
    try:
        run_sync(promise)
    except JsException as e:
        raise OperationalError(str(e)) from e


class StorageTransaction:
    """Keeps a `ctx.storage.transaction()` open until `end()` is called.

    The transaction lasts until the promise returned by its callback settles. The runtime
    holds back all other requests to the object in the meantime.
    """

    def __init__(self, storage):
        from js import Promise

        opened = Promise.withResolvers()
        self._finished = Promise.withResolvers()

        def callback(txn):
            self._txn = txn
            opened.resolve()
            return self._finished.promise

        self._callback = create_proxy(callback)
        # The SDK's binding wrapper would only start the transaction once awaited.
        storage = getattr(storage, "_binding", storage)
        self._done = storage.transaction(self._callback)
        try:
            # `opened` never resolves if the transaction fails to start.
            _wait(Promise.race(to_js([opened.promise, self._done])))
        except BaseException:
            self._finished.reject()
            raise

    def end(self, commit):
        if not commit:
            self._txn.rollback()
        self._finished.resolve()
        try:
            _wait(self._done)
        finally:
            self._callback.destroy()
