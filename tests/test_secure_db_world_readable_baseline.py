"""Secret-bearing service DBs are owner-only regardless of umask (#318).

``SecureDbService`` creates the data dir 0700, ``connect()`` chmods the file
to 0600 right after creation, the encryption-toggle migration dump is
pre-created 0600 and removed in a ``finally``, and live-file modes are
re-hardened after ``os.replace``.

Observation smokes: materialise a fresh service DB under a pinned 022 umask
and READ its real file/dir modes; probe the source for the hardening. No
timestamps, tab ids or wording snapshots beyond the mode bits.
"""

from __future__ import annotations

import os
import stat
import sys
import tempfile
from pathlib import Path

import pytest

from app_check import ROOT  # puts ROOT on sys.path

SERVICE = ROOT / "secure_db_service" / "service.py"


def _fresh_db(tmp: Path) -> Path:
    """Create a fresh service DB under a pinned 022 umask; return its path."""
    from secure_db_service import SecureDbService

    db = tmp / "cognithor.db"
    old_umask = os.umask(0o022)
    try:
        svc = SecureDbService(db, use_encryption=False)
        conn = svc.connect()
        conn.close()
    finally:
        os.umask(old_umask)
    return db


def test_fresh_service_db_is_owner_only_fix():
    """#318 fixed: fresh DB is 0600 even under a 022 umask."""
    if sys.platform == "win32":
        pytest.skip("POSIX permission bits are not enforced on Windows")
    with tempfile.TemporaryDirectory() as tmp:
        db = _fresh_db(Path(tmp))
        mode = stat.S_IMODE(db.stat().st_mode)
        assert mode == 0o600, oct(mode)
        assert not mode & 0o077


def test_service_db_dir_is_owner_only_fix():
    """#318 fixed: the service data dir is 0700, not the umask default."""
    if sys.platform == "win32":
        pytest.skip("POSIX permission bits are not enforced on Windows")
    with tempfile.TemporaryDirectory() as tmp:
        sub = Path(tmp) / "data"
        from secure_db_service import SecureDbService

        old_umask = os.umask(0o022)
        try:
            svc = SecureDbService(sub / "cognithor.db", use_encryption=False)
            svc.connect().close()
        finally:
            os.umask(old_umask)
        mode = stat.S_IMODE(sub.stat().st_mode)
        assert mode == 0o700, oct(mode)


def test_permission_hardening_in_source_fix():
    """#318 fixed: chmod calls exist for dir, live file and migration temp."""
    src = SERVICE.read_text(encoding="utf-8")
    assert "os.chmod(self.db_path.parent, 0o700)" in src
    assert "os.chmod(self.db_path, 0o600)" in src
    assert "os.open(temp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)" in src


def test_migration_temp_cleaned_up_fix():
    """#318 fixed: the toggle removes the temp dump in a finally."""
    src = SERVICE.read_text(encoding="utf-8")
    assert "a failed enable/disable must never leave" in src
    assert "if temp_path.exists():" in src
