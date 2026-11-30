"""text_diff refuses raw service-DB bytes (#469).

``resolve_fs_path()`` permits ``<repo>/data/cognithor.db`` because the service
DB lives under the default workspace root. ``read_from_file`` and
``sqlite_query`` apply a non-overridable service-path deny-list after
resolution; before the #469 fix, ``text_diff._read_side`` went straight from the
containment check to ``open()``. Re-sending the bounded opening lines of the DB
as the inline ``a`` side shifted the 12,000-char result window onto the
signing-key line, so the value that signs every JWT landed in the execute
result, the past action, and — on a labeled tab — every rebuilt context.

Observation smokes, no live secret: structural facts pin the guard, and one
functional call diffs an inline prefix against a sentinel-bearing fake
``cognithor.db`` in a temp root, READING a uniform denial instead of the
sentinel. A control confirms the same file is refused by ``read_from_file``.
Flipped by the #469 fix. No app, core or shared-lib edits.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from app_check import ROOT

from apps._lib.path_guard import PathAccessError
from apps.read_from_file.handler import execute_read_file
from apps.text_diff.handler import _read_side, execute_text_diff

SECRET = "JWT_SIGNING_SENTINEL_469"


def _source(app_id: str) -> str:
    return (Path(ROOT) / "apps" / app_id / "handler.py").read_text(encoding="utf-8")


def test_read_from_file_guard_and_text_diff_guard() -> None:
    """Fixed (#469): text_diff carries the same deny-list as read_from_file."""
    read_src = _source("read_from_file")
    assert "def _service_path_error(" in read_src
    assert "cognithor.db" in read_src
    assert "Service configuration paths are not accessible to apps" in read_src

    diff_src = _source("text_diff")
    assert "def _read_side(" in diff_src
    assert "resolved = resolve_fs_path(" in diff_src
    assert 'with open(resolved, "r", encoding="utf-8"' in diff_src
    for token in ("_service_path_error", "Service configuration", "cognithor.db"):
        assert token in diff_src
    assert diff_src.index("service_error = _service_path_error(resolved)") < diff_src.index(
        'with open(resolved, "r", encoding="utf-8"'
    )


def test_inline_alignment_is_denied_before_any_bytes_are_read() -> None:
    """Fixed (#469): the secret-bearing alignment attempt is refused, while
    read_from_file refuses the very same file before any bytes are rendered.
    """
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "cognithor.db"
        lines = [f"line{i:03d}" for i in range(1, 201)]
        lines[99] = f"secret_key = {SECRET}"
        db.write_text("\n".join(lines) + "\n", encoding="utf-8")
        cfg = {"fs_allow_roots": [tmp]}

        with pytest.raises(PathAccessError):
            _read_side(None, str(db), cfg, "after")

        prefix = "\n".join(lines[:99])
        diff = execute_text_diff(
            a=prefix,
            b_path=str(db),
            context_lines=0,
            max_lines=400,
            app_config=cfg,
        )
        assert diff["success"] is False, diff
        assert "Service configuration paths are not accessible" in diff["error"]
        assert SECRET not in repr(diff)

        read = execute_read_file(str(db), app_config=cfg)
        assert read["success"] is False
        assert "Service configuration paths are not accessible" in read["error"]
