"""Fail-closed encryption boundary without a sqlcipher driver (#346, #219).

On hosts with neither ``pysqlcipher3`` nor ``sqlcipher3`` installed,
requesting ``use_encryption=True`` must NOT silently rewrite the caller's
security request to plaintext SQLite. ``SecureDbService`` refuses: every
connect/execute/query path raises ``NoCipherDriverError``, no plaintext
database file is created, ``use_encryption`` stays True, and unencrypted
services keep working. Observe behavior; no source edits. No issue status
flips. Skipped on hosts that do have a sqlcipher driver.
"""

from __future__ import annotations

import importlib.util

import pytest

from secure_db_service import NoCipherDriverError, SecureDbService


def _cipher_driver_available() -> bool:
    return any(
        importlib.util.find_spec(name) is not None
        for name in ("pysqlcipher3", "sqlcipher3")
    )


pytestmark = pytest.mark.skipif(
    _cipher_driver_available(),
    reason="a sqlcipher driver is installed; no-cipher fail-closed branch is unreachable",
)


def test_use_encryption_without_cipher_driver_raises_on_connect(tmp_path) -> None:
    svc = SecureDbService(tmp_path / "enc.db", use_encryption=True)
    assert svc.use_encryption is True
    with pytest.raises(NoCipherDriverError):
        svc.connect()
    assert svc.use_encryption is True, "request must not be silently rewritten to plaintext"


def test_execute_and_query_fail_closed_without_cipher_driver(tmp_path) -> None:
    svc = SecureDbService(tmp_path / "enc.db", use_encryption=True)
    operations = (
        lambda: svc.execute("CREATE TABLE t (k INTEGER)"),
        lambda: svc.query("SELECT 1"),
        lambda: svc.query_one("SELECT 1"),
    )
    for operation in operations:
        with pytest.raises(NoCipherDriverError):
            operation()


def test_no_plaintext_db_written_on_refusal(tmp_path) -> None:
    db_path = tmp_path / "enc.db"
    svc = SecureDbService(db_path, use_encryption=True)
    with pytest.raises(NoCipherDriverError):
        svc.execute("CREATE TABLE t (k INTEGER)")
    assert not db_path.exists(), "refusal must not create a plaintext SQLite file"
    assert list(tmp_path.iterdir()) == [], "refusal must not leave stray files behind"


def test_unencrypted_service_still_works_without_cipher_driver(tmp_path) -> None:
    svc = SecureDbService(tmp_path / "plain.db", use_encryption=False)
    svc.execute("CREATE TABLE t (k INTEGER)")
    svc.execute("INSERT INTO t VALUES (1)")
    row = svc.query_one("SELECT k FROM t")
    assert row is not None and row["k"] == 1
    assert svc.use_encryption is False
