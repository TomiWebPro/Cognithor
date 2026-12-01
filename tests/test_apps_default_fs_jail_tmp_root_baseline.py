"""Default FS jail is workspace-only; /tmp is never an implicit root (#449).

``get_allowed_roots()`` with no config returns the workspace only. The shared
system temp dir is denied by default (explicit ``fs_allow_roots`` still
widens), and an ``agent_id``-carrying config gains a private 0700 scratch dir
under the workspace instead of the shared tree.

Observation smokes, no wording snapshots: structural facts plus real handler
calls showing /tmp denied by default, the workspace allowed, and an explicit
root still widening. Temp roots only.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

from app_check import ROOT

from apps._lib.path_guard import PathAccessError, get_allowed_roots, resolve_fs_path
from apps.read_from_file.handler import execute_read_file
from apps.write_to_file.handler import execute_write_file

SENTINEL = "SENTINEL-449"


def test_default_roots_are_workspace_only_fix() -> None:
    """#449 fixed: docs say workspace-only and /tmp is not a default root."""
    src = (ROOT / "apps" / "_lib" / "path_guard.py").read_text(encoding="utf-8")
    assert "workspace-only by default" in src
    assert "tempfile.gettempdir()" not in src

    roots = get_allowed_roots()
    assert os.path.realpath(os.getcwd()) in roots
    assert not any(
        os.path.realpath(tempfile.gettempdir()) == r for r in roots
    ), roots


def test_guard_denies_shared_tmp_by_default_fix() -> None:
    """#449 fixed: the shared guard rejects /tmp with no config."""
    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".txt", delete=False, dir=tempfile.gettempdir()
    ) as handle:
        handle.write(SENTINEL + "\n")
        target = handle.name
    try:
        with pytest.raises(PathAccessError):
            resolve_fs_path(target)
        # Control: explicit fs_allow_roots still widens when asked.
        assert resolve_fs_path(
            target, app_config={"fs_allow_roots": [tempfile.gettempdir()]}
        ) == os.path.realpath(target)
    finally:
        os.unlink(target)


def test_fs_apps_deny_tmp_with_no_config_fix() -> None:
    """#449 fixed: real handlers deny /tmp with default config, allow workspace."""
    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".txt", delete=False, dir=tempfile.gettempdir()
    ) as handle:
        handle.write(SENTINEL + "\n")
        source = handle.name
    written = source + ".agent-written"
    try:
        read = execute_read_file(source)
        assert read["success"] is False
        assert "outside allowed roots" in read["error"]

        write = execute_write_file(written, SENTINEL)
        assert write["success"] is False
        assert not os.path.exists(written)
    finally:
        if os.path.exists(written):
            os.unlink(written)
        if os.path.exists(source):
            os.unlink(source)


def test_private_scratch_for_agent_config_fix(tmp_path: Path) -> None:
    """#449 fixed: an agent_id config gains a private 0700 scratch dir."""
    import stat

    cfg = {"agent_id": "agent-449"}
    roots = get_allowed_roots(cfg, default_root=str(tmp_path))
    scratch = [r for r in roots if ".cognithor-scratch" in r]
    assert len(scratch) == 1
    assert os.path.isdir(scratch[0])
    assert stat.S_IMODE(os.stat(scratch[0]).st_mode) == 0o700
    inner = os.path.join(scratch[0], "note.txt")
    assert resolve_fs_path(inner, app_config={"fs_allow_roots": [str(tmp_path)]})
