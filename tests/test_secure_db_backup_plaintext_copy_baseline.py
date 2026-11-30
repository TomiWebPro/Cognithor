"""SecureDbService.backup() writes a plaintext, world-readable DB copy (#463).

``backup()`` (secure_db_service/service.py:421-433) opens the destination with
stock ``sqlite3.connect`` — no SQLCipher driver, no ``PRAGMA key``, no chmod —
then calls ``src_conn.backup(dst_conn)``, streaming the source's *decrypted*
page image into a completely ordinary SQLite file created with the default
umask.  ``connect()`` (:171-197) by contrast does select the driver and apply
``PRAGMA key``, so the omission is accidental.  With ``secret_key`` seeded into
api_config in that same DB, a routine "encrypted backup" leaves the live JWT
signing secret readable by any local user with plain sqlite3 — no API access
and no FS-jail escape required.

Observation smokes, no wording snapshots: pin the driver / key / mode omission
structurally against connect(), then run a real backup() and read the copy back
with plain sqlite3 under a pinned 022 umask and READ its mode.  No service edits.
"""

from __future__ import annotations

import inspect
import os
import sqlite3
import stat
import tempfile
from pathlib import Path

from app_check import ROOT  # puts ROOT on sys.path

from secure_db_service.service import SecureDbService


def test_backup_omits_driver_key_and_mode_hardening_known_baseline() -> None:
    """KNOWN BASELINE (#463): destination uses stock sqlite3, no key, no chmod."""
    src = inspect.getsource(SecureDbService.backup)
    assert "sqlite3.connect(str(target))" in src
    assert "src_conn.backup(dst_conn)" in src
    assert "_get_driver" not in src
    assert "PRAGMA key" not in src
    assert "chmod" not in src
    assert "0o600" not in src
    assert "NoEncryptionKeyError" not in src


def test_connect_does_apply_key_and_driver_control() -> None:
    """Control (#463): connect() selects the driver and applies PRAGMA key."""
    src = inspect.getsource(SecureDbService.connect)
    assert "driver = self._get_driver()" in src
    assert "PRAGMA key" in src
    assert "NoEncryptionKeyError" in src


def test_backup_copy_is_plain_sqlite_readable_without_key_known_baseline() -> None:
    """KNOWN BASELINE (#463): the copy opens with stock sqlite3, secret intact."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        src_path = root / "live.db"
        dst_path = root / "live.db.backup"

        svc = SecureDbService(src_path, use_encryption=False)
        conn = svc.connect()
        conn.execute("CREATE TABLE api_config (key TEXT, value TEXT)")
        conn.execute(
            "INSERT INTO api_config (key, value) VALUES (?, ?)",
            ("secret_key", "deadbeef" * 8),
        )
        conn.commit()
        conn.close()

        old_umask = os.umask(0o022)
        try:
            svc.backup(dst_path)
        finally:
            os.umask(old_umask)

        # Plain sqlite3 opens the copy with no key at all — exactly the bug when
        # the source is SQLCipher-encrypted.
        plain = sqlite3.connect(str(dst_path))
        try:
            value = plain.execute(
                "SELECT value FROM api_config WHERE key = ?", ("secret_key",)
            ).fetchone()[0]
        finally:
            plain.close()
        assert value == "deadbeef" * 8

        # And the destination is created with the default (world-readable) mode.
        assert stat.S_IMODE(dst_path.stat().st_mode) == 0o644
