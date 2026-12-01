"""Request-scoped DB connection is owned per-service, not shared (#461, FIXED).

``_request_cnx`` remains a module-level ContextVar (context propagation needs
that), but it now stores ``(owner_service, connection)`` and ``connection()``
reuses the pinned handle only when the owner IS self — so ``LogDatabase``
(a different file) can never write through the main-DB handle the API
middleware pinned. ``DbLogHandler.emit()`` also swallows write failures so a
failed log write cannot abort a request.
"""

from __future__ import annotations

import inspect
import logging
import sqlite3

from log_service.handler import DbLogHandler
from secure_db_service.service import SecureDbService


def test_request_connection_is_owner_keyed() -> None:
    """FIXED (#461): the pinned handle is reused only by its owning service."""
    req_src = inspect.getsource(SecureDbService.request_connection)
    assert "_request_cnx.set((self, conn))" in req_src

    src = inspect.getsource(SecureDbService.connection)
    assert "owner is self" in src


def test_connection_ignores_foreign_service_connection(tmp_path) -> None:
    """FIXED (#461): a handle pinned by another service is not reused."""
    import contextvars
    from secure_db_service import service as svc_mod

    svc_a = SecureDbService(db_path=tmp_path / "a.db")
    svc_b = SecureDbService(db_path=tmp_path / "b.db")
    foreign = sqlite3.connect(":memory:")
    try:
        token = svc_mod._request_cnx.set((svc_a, foreign))
        try:
            with svc_b.connection() as conn:
                assert conn is not foreign
        finally:
            svc_mod._request_cnx.reset(token)
        assert isinstance(svc_mod._request_cnx, contextvars.ContextVar)
    finally:
        foreign.close()


def test_connection_reuses_own_pinned_connection(tmp_path) -> None:
    """The owning service still reuses its pinned handle (no behavior loss)."""
    from secure_db_service import service as svc_mod

    svc = SecureDbService(db_path=tmp_path / "a.db")
    with svc.request_connection() as pinned:
        with svc.connection() as reused:
            assert reused is pinned


def test_log_handler_emit_swallows_write_errors() -> None:
    """FIXED (#461): a failed log write cannot propagate to the request."""
    src = inspect.getsource(DbLogHandler.emit)
    assert "except Exception" in src

    class _Boom:
        def error(self, *a, **k):
            raise sqlite3.OperationalError("no such table: log_entries")

        warning = error
        notify = error
        normal_operation = error

    handler = DbLogHandler.__new__(DbLogHandler)
    handler._svc = _Boom()
    record = logging.LogRecord(
        name="x", level=logging.INFO, pathname="/tmp/f.py",
        lineno=1, msg="hello", args=(), exc_info=None,
    )
    handler.emit(record)  # must not raise
