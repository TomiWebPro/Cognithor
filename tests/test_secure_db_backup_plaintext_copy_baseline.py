"""SecureDbService.backup() keeps encryption and is owner-only (#463).

``backup()`` mirrors the source's driver and key on the destination
(``sqlite3.Connection.backup()`` moves *decrypted* pages, so a stock-sqlite3
destination silently stripped SQLCipher), pre-creates the target 0600, and
fails closed when encryption is requested but no key exists.

Observation smokes, no wording snapshots: structural checks plus a real
backup() of a plaintext DB (readable copy intact, mode 0600 under a 022
umask). Encrypted-source round-trips need a SQLCipher driver; the key-mirror
code path is pinned structurally.
"""

from __future__ import annotations

import inspect
import os
import sqlite3
import stat
import sys
import tempfile
from pathlib import Path

from secure_db_service.service import SecureDbService


def test_backup_mirrors_driver_key_and_mode_fix() -> None:
    """#463 fixed: destination uses the service driver + PRAGMA key, 0600."""
    src = inspect.getsource(SecureDbService.backup)
    assert "sqlite3.connect(str(target))" not in src
    assert "src_conn.backup(dst_conn)" in src
    assert "driver = self._get_driver()" in src
    assert "PRAGMA key" in src
    assert "os.chmod(target, 0o600)" in src
    assert "0o600" in src
    assert "NoEncryptionKeyError" in src


def test_backup_copy_intact_and_owner_only_fix() -> None:
    """#463 fixed: the copy holds all rows and is 0600 under a 022 umask."""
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

        plain = sqlite3.connect(str(dst_path))
        try:
            value = plain.execute(
                "SELECT value FROM api_config WHERE key = ?", ("secret_key",)
            ).fetchone()[0]
        finally:
            plain.close()
        assert value == "deadbeef" * 8

        if sys.platform != "win32":
            # Windows does not enforce POSIX permission bits (ACLs inherit).
            assert stat.S_IMODE(dst_path.stat().st_mode) == 0o600
