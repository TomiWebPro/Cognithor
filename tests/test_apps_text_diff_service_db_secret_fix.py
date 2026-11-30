"""Regression: text_diff denies service-owned files before reading (#469).

`_read_side` resolved and opened any in-jail file, so the service DB's bytes
could be diffed and the JWT signing-key line shifted into the 12k result window
by re-sending the opening lines as the inline side. The app now applies the
#182 service-path deny-list immediately after resolution.

Temp roots and a sentinel file only; no live secrets, no network.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from apps._lib.path_guard import PathAccessError
from apps.text_diff.handler import _read_side, execute_text_diff

SECRET = "JWT_SIGNING_SENTINEL_469"


def _cfg(root: Path) -> dict:
    return {"fs_allow_roots": [str(root)]}


def test_read_side_refuses_service_db_before_opening(tmp_path: Path) -> None:
    db = tmp_path / "cognithor.db"
    db.write_text(f"secret_key={SECRET}\n", encoding="utf-8")

    with pytest.raises(PathAccessError) as excinfo:
        _read_side(None, str(db), _cfg(tmp_path), "after")

    assert "Service configuration paths are not accessible" in str(excinfo.value)


def test_inline_alignment_cannot_expose_service_db_secret(tmp_path: Path) -> None:
    db = tmp_path / "cognithor.db"
    lines = [f"line{i:03d}" for i in range(1, 201)]
    lines[99] = f"secret_key = {SECRET}"
    db.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # The pre-fix exploit: the agent re-sends the first 99 lines it already saw
    # as the inline side, moving the secret line to the top of the diff.
    prefix = "\n".join(lines[:99])
    result = execute_text_diff(
        a=prefix,
        b_path=str(db),
        context_lines=0,
        max_lines=400,
        app_config=_cfg(tmp_path),
    )

    assert result["success"] is False
    assert "Service configuration paths are not accessible" in result["error"]
    assert SECRET not in result.get("diff", "")
    assert SECRET not in repr(result)


def test_symlink_alias_to_service_db_is_denied(tmp_path: Path) -> None:
    db = tmp_path / "cognithor.db"
    db.write_text(f"secret_key={SECRET}\n", encoding="utf-8")
    alias = tmp_path / "before.txt"
    alias.symlink_to(db)

    result = execute_text_diff(a="", a_path=str(alias), b="", app_config=_cfg(tmp_path))

    assert result["success"] is False
    assert "Service configuration paths are not accessible" in result["error"]
    assert SECRET not in repr(result)


def test_ordinary_files_still_diff(tmp_path: Path) -> None:
    before = tmp_path / "before.txt"
    after = tmp_path / "after.txt"
    before.write_text("a\nb\n", encoding="utf-8")
    after.write_text("a\nc\n", encoding="utf-8")

    result = execute_text_diff(
        a_path=str(before), b_path=str(after), app_config=_cfg(tmp_path)
    )

    assert result["success"] is True, result
    assert result["changed"] is True
    assert "-b" in result["diff"] and "+c" in result["diff"]


def test_ordinary_service_named_but_unrelated_file_is_allowed(tmp_path: Path) -> None:
    # The deny-list is name/dir based, not a blanket refusal of all files.
    before = tmp_path / "notes.db.txt"
    after = tmp_path / "notes.db.txt.new"
    before.write_text("one\n", encoding="utf-8")
    after.write_text("two\n", encoding="utf-8")

    result = execute_text_diff(
        a_path=str(before), b_path=str(after), app_config=_cfg(tmp_path)
    )

    assert result["success"] is True, result
