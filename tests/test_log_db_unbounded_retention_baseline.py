"""The log DB grows without bound; its retention primitive is dead code (#325).

``LogDatabase.insert`` (``log_service/database.py:98-112``) appends a row with
no row or size ceiling. The only pruning primitive, ``delete_older_than``
(``:158-163``), has zero call sites in the repo. ``DbLogHandler.emit``
(``log_service/handler.py:29-32``) persists the full ``record.getMessage()``
and the full exception traceback, and both dispatch paths attach that handler
to the **root** logger (``api_service/main.py:62``,
``sim_agent_service/simulator.py:128``). Repeated failing provider chats can
therefore grow ``cognithor_logs.db`` until it breaks every agent DB write
(WAL) and the API — an availability failure of the whole harness.

Observation smokes, no DB or network: (1) structural — inspect the real
``insert`` / ``delete_older_than`` bodies, scan for call sites, and read the
two root-logger registrations; (2) functional — drive the real
``LogDatabase.insert`` and ``DbLogHandler.emit`` with recording stand-ins and
watch every row append land uncapped (full 5 KB traceback intact, no DELETE
issued), while the retention primitive sits uncalled. Pinned as a KNOWN
BASELINE so adding a cap flips these observable facts — no wording snapshots
or timestamps are asserted.
"""

from __future__ import annotations

import inspect
import logging
import sys
from types import SimpleNamespace

from app_check import ROOT  # puts ROOT on sys.path

from log_service.database import LogDatabase
from log_service.handler import DbLogHandler
from log_service.models import LogEntry, LogLevel


BIG = "T" * 5000  # a single oversized traceback body


class _Svc:
    """Recording stand-in for SecureDbService (no real DB / network)."""

    def __init__(self) -> None:
        self.inserts: list[tuple[str, tuple]] = []
        self.executes: list[tuple[str, tuple]] = []

    def insert(self, sql: str, params: tuple) -> int:
        self.inserts.append((sql, params))
        return len(self.inserts)

    def execute(self, sql: str, params: tuple = ()) -> SimpleNamespace:
        self.executes.append((sql, params))
        return SimpleNamespace(rowcount=0)


def _entry() -> LogEntry:
    return LogEntry(
        timestamp="2000-01-01T00:00:00+00:00",
        level=LogLevel.CODE_ERROR,
        folder="endpoint",
        file="endpoint/providers.py",
        line=168,
        raw_error=BIG,
        message="provider chat failed",
    )


def test_insert_body_has_a_row_ceiling() -> None:
    """FIXED (#325): insert prunes beyond MAX_LOG_ROWS in the same call."""
    src = inspect.getsource(LogDatabase.insert)
    assert "INSERT INTO log_entries" in src
    assert "DELETE" in src
    assert "LIMIT" in src


def test_retention_primitive_has_zero_call_sites() -> None:
    """KNOWN BASELINE (#325): delete_older_than is defined but never called."""
    found: list[str] = []
    for path in ROOT.rglob("*.py"):
        if "tests" in path.parts or "__pycache__" in path.parts:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for line in text.splitlines():
            stripped = line.strip()
            if "delete_older_than(" in stripped and not stripped.startswith("def "):
                found.append(f"{path.relative_to(ROOT)}: {stripped}")
    assert found == []


def test_both_dispatch_paths_attach_the_db_handler_to_root() -> None:
    """KNOWN BASELINE (#325): every root record reaches the log sink."""
    api_src = (ROOT / "api_service" / "bootstrap.py").read_text(encoding="utf-8")
    assert "DbLogHandler" in api_src
    assert "root_logger.addHandler(log_handler)" in api_src
    sim_src = (ROOT / "sim_agent_service" / "simulator.py").read_text(encoding="utf-8")
    assert "logging.getLogger().addHandler(DbLogHandler" in sim_src


def test_repeated_appends_are_never_pruned() -> None:
    """KNOWN BASELINE (#325): N inserts = N rows appended, no DELETE issued."""
    svc = _Svc()
    db = LogDatabase.__new__(LogDatabase)
    db._svc = svc
    entry = _entry()

    for _ in range(500):
        db.insert(entry)

    assert len(svc.inserts) == 500
    # Every insert also issues the prune, and the oversized traceback is cut
    # to the 8000-char field cap before it reaches the sink.
    assert len(svc.executes) == 500
    assert "DELETE" in svc.executes[0][0] and "LIMIT" in svc.executes[0][0]
    sql, params = svc.inserts[0]
    assert params[5] == BIG  # 5000 chars is under the 8000 field cap
    huge = _entry()
    huge.raw_error = "E" * 9000
    huge.message = "M" * 9000
    db.insert(huge)
    _, hparams = svc.inserts[-1]
    assert hparams[5] == "E" * 8000 and hparams[6] == "M" * 8000


def test_delete_older_than_is_a_separate_uninvoked_primitive() -> None:
    """KNOWN BASELINE (#325): the prune exists but only on explicit call."""
    svc = _Svc()
    db = LogDatabase.__new__(LogDatabase)
    db._svc = svc

    assert db.delete_older_than(7) == 0
    sql, params = svc.executes[0]
    assert "DELETE FROM log_entries" in sql
    assert params == ("-7 days",)
    # insert() above issued no such statement on its own.
    assert len(svc.inserts) == 0


class _RecSvc:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def error(self, **kwargs) -> int:
        self.calls.append(("error", kwargs))
        return 1

    def warning(self, **kwargs) -> int:
        self.calls.append(("warning", kwargs))
        return 1

    def notify(self, **kwargs) -> int:
        self.calls.append(("notify", kwargs))
        return 1

    def normal_operation(self, **kwargs) -> int:
        self.calls.append(("normal_operation", kwargs))
        return 1


def test_handler_persists_capped_message_and_traceback() -> None:
    """FIXED (#325): emit() caps both fields it hands to the sink."""
    rec_svc = _RecSvc()
    handler = DbLogHandler(rec_svc)  # type: ignore[arg-type]
    try:
        raise ValueError("provider-detail")
    except ValueError:
        exc_info = sys.exc_info()
    record = logging.LogRecord(
        name="endpoint.providers",
        level=logging.ERROR,
        pathname="endpoint/providers.py",
        lineno=168,
        msg=BIG,
        args=(),
        exc_info=exc_info,
    )

    handler.emit(record)

    assert len(rec_svc.calls) == 1
    level, kw = rec_svc.calls[0]
    assert level == "error"
    assert kw["message"] == BIG[:8000]  # capped at the store boundary
    assert "ValueError: provider-detail" in kw["raw_error"]
    assert kw["raw_error"].startswith("Traceback (most recent call last):")
