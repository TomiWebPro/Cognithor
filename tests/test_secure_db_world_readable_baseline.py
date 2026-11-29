"""Secret-bearing service DBs are created world-readable with no hardening (#318).

``SecureDbService.__init__`` creates the data directory with default permissions
(``secure_db_service/service.py:131``: ``mkdir(parents=True, exist_ok=True)``)
and ``connect()`` lets SQLite create the file with the OS default mode
(``:186``: ``driver.connect(str(self.db_path))``). No ``chmod``/``umask`` appears
anywhere in the Python source, so under the standard 022 umask a fresh service
DB is 0644 — any local user can read ``api_config.secret_key`` (the live JWT
signing secret), ``api_users.hashed_password`` and provider config without ever
going through the agent, the API or the filesystem jail. The encryption-toggle
plaintext migration dump uses a predictable ``.<epoch>.tmp`` path (``:366``)
with the same mode.

Observation smokes: materialise a fresh service DB under a pinned 022 umask and
READ its real file mode, then probe the source for the absent hardening. Pinned
as a KNOWN BASELINE so a 0700-dir / 0600-file fix flips these into owner-only
modes. No timestamps, tab ids or wording snapshots beyond the mode bits.
"""

from __future__ import annotations

import os
import stat
import tempfile
from pathlib import Path

import pytest

from app_check import ROOT  # puts ROOT on sys.path

SERVICE = ROOT / "secure_db_service" / "service.py"


def _fresh_db_mode(tmp: Path) -> int:
    """Create a fresh service DB under a pinned 022 umask; return its file mode."""
    from secure_db_service import SecureDbService

    db = tmp / "cognithor.db"
    old_umask = os.umask(0o022)
    try:
        svc = SecureDbService(db, use_encryption=False)
        conn = svc.connect()
        conn.close()
    finally:
        os.umask(old_umask)
    return stat.S_IMODE(db.stat().st_mode)


def test_fresh_service_db_is_world_readable_known_baseline():
    """KNOWN BASELINE (#318): a fresh service DB is mode 0644, not 0600."""
    with tempfile.TemporaryDirectory() as tmp:
        mode = _fresh_db_mode(Path(tmp))
        assert mode == 0o644
        assert mode & 0o004  # world-readable ("other" bit)
        assert mode & 0o040  # group-readable


def test_no_permission_hardening_in_source_known_baseline():
    """KNOWN BASELINE (#318): no chmod/umask; dir and file are default-created."""
    src = SERVICE.read_text(encoding="utf-8")
    assert "chmod" not in src
    assert "umask" not in src
    assert "self.db_path.parent.mkdir(parents=True, exist_ok=True)" in src
    assert "driver.connect(str(self.db_path))" in src


def test_plaintext_migration_dump_path_is_predictable_known_baseline():
    """KNOWN BASELINE (#318): the toggle writes a predictable .<epoch>.tmp copy."""
    src = SERVICE.read_text(encoding="utf-8")
    assert 'self.db_path.with_suffix(f".{int(_time.time())}.tmp")' in src
