"""Request-scoped DB connection is a module global shared by every SecureDbService (#461).

``_request_cnx`` (secure_db_service/service.py:13-15) is a single module-level
ContextVar.  ``connection()`` yields whatever connection it holds without
checking it belongs to ``self``, and the API middleware fills it with the main
DB's connection for the whole request — so ``LogDatabase`` (a different file)
writes through the main DB's connection and hits ``no such table: log_entries``.
``DbLogHandler.emit()`` has no error guard, so that write failure propagates and
can abort the request.

Observation smokes, no wording snapshots: pin the shared-global / no-ownership
boundary structurally, then drive ``connection()`` with a foreign contextvar
value and watch it hand that foreign connection back.  No service or core edits.
"""

from __future__ import annotations

import contextvars
import inspect

from log_service.handler import DbLogHandler
from secure_db_service import service as svc_mod
from secure_db_service.service import SecureDbService


def test_request_connection_is_one_module_global_known_baseline() -> None:
    """KNOWN BASELINE (#461): the contextvar is module-level, not per-instance."""
    assert isinstance(svc_mod._request_cnx, contextvars.ContextVar)
    assert "_request_cnx" not in SecureDbService.__dict__  # no per-instance one

    req_src = inspect.getsource(SecureDbService.request_connection)
    assert "_request_cnx.set(conn)" in req_src
    assert "_request_cnx.reset(token)" in req_src


def test_connection_yields_foreign_connection_without_ownership_check_known_baseline() -> None:
    """KNOWN BASELINE (#461): connection() reuses any global connection as-is."""
    src = inspect.getsource(SecureDbService.connection)
    assert "existing = _request_cnx.get()" in src
    assert "yield existing" in src
    assert "self.db_path" not in src  # never checks it is this service's DB
    assert " is self" not in src  # never checks the owning instance


def test_connection_hands_back_the_contextvar_connection() -> None:
    """Observation (#461): a foreign connection set on the global is what connection() yields."""
    sentinel = object()
    token = svc_mod._request_cnx.set(sentinel)  # type: ignore[arg-type]
    try:
        bound = SecureDbService.connection.__get__(object())
        with bound() as yielded:
            assert yielded is sentinel
    finally:
        svc_mod._request_cnx.reset(token)


def test_log_handler_emit_has_no_write_error_guard_known_baseline() -> None:
    """KNOWN BASELINE (#461): a failed log write propagates to the request."""
    src = inspect.getsource(DbLogHandler.emit)
    assert "try:" not in src
    assert "except Exception" not in src
    assert "except:" not in src
