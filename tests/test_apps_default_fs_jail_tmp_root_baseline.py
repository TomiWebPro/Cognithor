"""Default FS jail silently grants every agent the shared world-writable /tmp (#449).

``apps/_lib/path_guard.py`` documents a "workspace-only by default" policy, but
with no ``fs_allow_roots``/``allowed_roots`` config ``get_allowed_roots()``
resolves to ``[cwd, tempfile.gettempdir()]``. Because ``resolve_fs_path()`` is
the single guard used by every filesystem app, each agent can read and write the
whole shared temp tree by default (including same-UID scratch files), even though
the documented jail is workspace-only. Service-path deny-lists from #182/#231/
#288/#338 only match repo-relative paths, never ``/tmp``, so they do not close it.

Observation smokes, no wording snapshots: structural facts (docstring claim vs
the unconditional ``tempfile.gettempdir()`` root) plus real handler calls
showing a temp file is readable and a temp target writable with no config, while
a path outside both roots is still denied. Pinned as a KNOWN BASELINE so the
gate's per-agent private-scratch default flips these. No app/_lib/core/issue edits.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from app_check import ROOT

from apps._lib.path_guard import PathAccessError, get_allowed_roots, resolve_fs_path
from apps.read_from_file.handler import execute_read_file
from apps.write_to_file.handler import execute_write_file

SENTINEL = "SENTINEL-449"


def test_default_roots_include_shared_temp_dir_despite_docstring_known_baseline() -> None:
    """KNOWN BASELINE (#449): docs say workspace-only; /tmp is a default root."""
    src = (ROOT / "apps" / "_lib" / "path_guard.py").read_text(encoding="utf-8")
    assert "workspace-only by default" in src
    assert "roots = [default_root or os.getcwd(), tempfile.gettempdir()]" in src

    roots = get_allowed_roots()
    assert tempfile.gettempdir() in roots  # the world-writable shared temp tree
    assert os.path.realpath(os.getcwd()) in roots  # workspace root still present


def test_guard_admits_tmp_but_denies_outside_both_roots_known_baseline() -> None:
    """KNOWN BASELINE (#449): the shared guard lets /tmp through by default."""
    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".txt", delete=False, dir=tempfile.gettempdir()
    ) as handle:
        handle.write(SENTINEL + "\n")
        target = handle.name
    try:
        # No PathAccessError: /tmp is inside the default roots.
        assert resolve_fs_path(target) == os.path.realpath(target)
        # Control: a path outside both default roots is still rejected.
        try:
            resolve_fs_path("/etc/passwd")
            raise AssertionError("expected PathAccessError for /etc/passwd")
        except PathAccessError:
            pass
    finally:
        os.unlink(target)


def test_fs_apps_read_and_write_tmp_with_no_config_known_baseline() -> None:
    """KNOWN BASELINE (#449): real handlers operate on /tmp with default config."""
    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".txt", delete=False, dir=tempfile.gettempdir()
    ) as handle:
        handle.write(SENTINEL + "\n")
        source = handle.name
    written = source + ".agent-written"
    try:
        read = execute_read_file(source)
        assert read["success"] is True
        assert SENTINEL in read["content"]

        write = execute_write_file(written, SENTINEL)
        assert write["success"] is True
        assert Path(written).read_text(encoding="utf-8") == SENTINEL
    finally:
        if os.path.exists(written):
            os.unlink(written)
        if os.path.exists(source):
            os.unlink(source)
