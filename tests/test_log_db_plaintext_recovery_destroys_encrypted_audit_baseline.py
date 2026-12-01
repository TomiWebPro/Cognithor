"""Plaintext-default LogDatabase + auto-_recover() destroy an encrypted audit log (#300).

`LogDatabase.__init__` builds a `SecureDbService` with `use_encryption=False`
unless a caller explicitly injects the flag. Against an SQLCipher log file a
plain sqlite3 connection raises "file is not a database"; `_init_db` treats
that as corruption and `_recover()` calls `self.db_path.unlink()` before
rebuilding the DB as plaintext. `EndpointManager._get_provider_instance` and
`cli_service.onboarding status` both construct log databases this way, so an
ordinary chat turn or a read-only status command can silently delete the audit
trail — with a correct key and driver present.

Observation smokes: drive the real `LogDatabase.__init__` with a recording
stand-in for `SecureDbService` that reproduces the wrong-driver error against
a simulated encrypted file, then READ the file and the recovery sequence.
Structural checks pin the missing log_service injection, the unconditional
unlink, and onboarding's plaintext-first probe order. KNOWN BASELINE so a
fail-closed fix flips these assertions. No protected-path edits.
"""

from __future__ import annotations

import inspect
import logging
import sqlite3
from pathlib import Path

import pytest

from log_service import database as log_db_module
from log_service import DbLogHandler
from log_service.database import LogDatabase
from endpoint.manager import EndpointManager
from endpoint.providers import HttpProvider
from cli_service import onboarding

SENTINEL = b"SQLCIPHER-ENCRYPTED-AUDIT-LOG-BASELINE-300"
PLAINTEXT_MARKER = b"PLAINTEXT-SQLITE-AUDIT-LOG-BASELINE-300"


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach leaking root DbLogHandlers around each test.

    Earlier modules in a combined run can leave a root ``DbLogHandler`` bound
    to a closed/plaintext DB. Its emit path then raises (and re-enters logging)
    while this test drives the plaintext-recovery branches, hiding the behavior
    under test. Same isolation as tests/test_core_context_build_edges.py;
    restore the original handlers afterwards so this module leaks nothing.
    """
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


class _RecordingSecureDbService:
    """Stand-in for SecureDbService: reproduces 'file is not a database'
    when a plaintext connection is opened against the simulated encrypted
    file, and records every construction / script so recovery is observable.
    """

    instances: list["_RecordingSecureDbService"] = []

    def __init__(self, db_path, use_encryption=False, **kwargs):
        self.db_path = Path(db_path)
        self.use_encryption = use_encryption
        self.kwargs = kwargs
        self.scripts: list[str] = []
        self.errors: list[str] = []
        self.__class__.instances.append(self)

    def execute_script(self, sql: str) -> None:
        self.scripts.append(sql)
        if (
            not self.use_encryption
            and self.db_path.exists()
            and self.db_path.read_bytes().startswith(SENTINEL)
        ):
            self.errors.append("file is not a database")
            raise sqlite3.DatabaseError("file is not a database")
        if not self.use_encryption:
            # A fresh plaintext DB is written after the destructive recovery.
            self.db_path.write_bytes(PLAINTEXT_MARKER)


@pytest.fixture(autouse=True)
def _fresh_recorder(monkeypatch, tmp_path):
    _RecordingSecureDbService.instances = []
    monkeypatch.setattr(log_db_module, "DB_PATH", tmp_path / "cognithor_logs.db")
    monkeypatch.setattr(
        log_db_module, "SecureDbService", _RecordingSecureDbService
    )


def _encrypted_file(tmp_path: Path) -> Path:
    path = tmp_path / "cognithor_logs.db"
    path.write_bytes(SENTINEL)
    return path


def test_control_encrypted_database_preserves_the_audit_file(tmp_path: Path) -> None:
    """Control (#300): with encryption injected, the audit file survives and
    no recovery is triggered.
    """
    path = _encrypted_file(tmp_path)

    LogDatabase(db_path=path, use_encryption=True)

    assert path.read_bytes().startswith(SENTINEL)
    assert len(_RecordingSecureDbService.instances) == 1
    assert _RecordingSecureDbService.instances[0].errors == []


def test_plaintext_against_encrypted_file_fails_closed_fix(tmp_path: Path) -> None:
    """#300 fixed: a plaintext open against an encrypted file raises instead
    of unlinking — the audit file survives byte-identical.
    """
    from log_service.database import LogDatabaseCorruptedError

    path = _encrypted_file(tmp_path)

    with pytest.raises(LogDatabaseCorruptedError):
        LogDatabase(db_path=path)  # use_encryption defaults to False

    assert path.read_bytes().startswith(SENTINEL)
    assert len(_RecordingSecureDbService.instances) == 1


def test_recover_fails_closed_on_a_present_file_fix() -> None:
    """#300 fixed: _recover raises on a present file — no unlink, no
    silent plaintext rebuild.
    """
    src = inspect.getsource(LogDatabase._recover)
    assert "self.db_path.unlink()" not in src
    assert "LogDatabaseCorruptedError" in src
    assert "raise" in src


def test_provider_instances_receive_the_manager_logger_fix() -> None:
    """#300 fixed: cached provider instances share the manager's logger, so
    a first chat turn cannot open a plaintext logger on the encrypted path.
    """
    get_src = inspect.getsource(EndpointManager._get_provider_instance)
    assert "HttpProvider(record, log_service=self.log)" in get_src

    provider_src = inspect.getsource(HttpProvider.__init__)
    assert "self.log = log_service or LogService()" in provider_src


def test_onboarding_status_detects_encryption_without_plaintext_probe_fix() -> None:
    """#300 fixed: status detects encryption from the SQLite header magic and
    constructs the log DB exactly once with the matching flag — no
    plaintext-first probe that could unlink the encrypted audit log.
    """
    src = inspect.getsource(onboarding.cmd_status)
    assert "for try_enc in [False, True]:" not in src
    assert "SQLite format 3" in src
    check_src = src.split("def _check_log_db", 1)[1].split("def _check_endpoint_db", 1)[0]
    assert "LogDatabase(use_encryption=use_encryption)" in check_src
    assert "db_path=" not in check_src
