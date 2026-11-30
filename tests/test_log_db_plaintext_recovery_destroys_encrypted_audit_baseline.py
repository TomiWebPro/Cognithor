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


def test_plaintext_default_deletes_the_encrypted_audit_log_known_baseline(tmp_path: Path) -> None:
    """KNOWN BASELINE (#300): the default (plaintext) LogDatabase turns a
    recoverable 'not a database' error into an unlink + plaintext rebuild.
    """
    path = _encrypted_file(tmp_path)

    LogDatabase(db_path=path)  # use_encryption defaults to False

    assert not path.read_bytes().startswith(SENTINEL)
    assert path.read_bytes().startswith(PLAINTEXT_MARKER)
    assert len(_RecordingSecureDbService.instances) == 2
    first, rebuilt = _RecordingSecureDbService.instances
    assert first.use_encryption is False
    assert first.errors == ["file is not a database"]
    assert rebuilt.use_encryption is False
    assert len(rebuilt.scripts) == 1  # schema recreated in the clear


def test_recover_unlinks_without_operator_confirmation_known_baseline() -> None:
    """KNOWN BASELINE (#300): _recover deletes the file outright — no key
    diagnostic, no fail-closed exception, no explicit operator action.
    """
    src = inspect.getsource(LogDatabase._recover)
    assert "self.db_path.unlink()" in src
    assert "raise" not in src
    assert "input(" not in src


def test_provider_instances_never_receive_the_encrypted_logger_known_baseline() -> None:
    """KNOWN BASELINE (#300): EndpointManager builds an encryption-aware
    logger but instantiate a bare HttpProvider, which falls back to a fresh
    plaintext LogService — the downgrade path from the issue.
    """
    mgr_src = inspect.getsource(EndpointManager.__init__)
    assert "LogDatabase(use_encryption=svc.use_encryption)" in mgr_src

    get_src = inspect.getsource(EndpointManager._get_provider_instance)
    assert "HttpProvider(record)" in get_src
    assert "log_service" not in get_src

    provider_src = inspect.getsource(HttpProvider.__init__)
    assert "self.log = log_service or LogService()" in provider_src


def test_onboarding_status_probes_plaintext_first_known_baseline() -> None:
    """KNOWN BASELINE (#300): the read-only status command tries plain-text
    access first (and constructs LogDatabase with no path / no flag), so it
    repeats the destructive probe before ever attempting encryption.
    """
    src = inspect.getsource(onboarding.cmd_status)
    assert "for try_enc in [False, True]:" in src
    check_src = src.split("def _check_log_db", 1)[1].split("def _check_endpoint_db", 1)[0]
    assert "LogDatabase(use_encryption=use_encryption)" in check_src
    assert "db_path=" not in check_src
