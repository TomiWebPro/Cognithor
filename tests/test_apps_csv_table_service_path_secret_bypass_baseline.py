"""csv_table and text_diff apply the service-path deny-list (#338).

`read_from_file` applies a non-overridable service-path deny-list after
`resolve_fs_path()` (`apps/read_from_file/handler.py:_service_path_error`,
issue #182). Before the #338 fix, `csv_table` went straight from the same
containment-only check to `open()` (`apps/csv_table/handler.py`), and
`text_diff._read_side` did the same. A file whose basename is a service config
name (e.g. `cognithor.db`, the JWT signing-key store) was previewed as CSV by
one app and refused by the other, even when both were jailed to the same root.

Observation smokes, no live secret: structural checks pin the guard in
`read_from_file`, `csv_table` and `text_diff`; one functional call reads a
sentinel-named `cognithor.db` in a temp root through the readers and READS the
uniform denial. Flipped by the #338 fix. No app/_lib edits.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app_check import ROOT

from apps.csv_table.handler import execute_csv_table
from apps.read_from_file.handler import execute_read_file

SECRET = "SUPERSECRET338"


def _src(*parts: str) -> str:
    return (Path(ROOT).joinpath(*parts)).read_text(encoding="utf-8")


def test_read_from_file_has_the_service_path_guard() -> None:
    """Control (#338): the shipped #182 guard is real and names the DB file."""
    src = _src("apps", "read_from_file", "handler.py")
    assert "def _service_path_error(" in src
    assert "service_error = _service_path_error(resolved)" in src
    assert "cognithor.db" in src
    assert "Service configuration paths are not accessible to apps" in src


def test_csv_table_and_text_diff_have_the_service_path_guard() -> None:
    """Fixed (#338): both alternate readers refuse service-owned paths before
    they open/read the resolved file.
    """
    csv_src = _src("apps", "csv_table", "handler.py")
    assert "abs_path = resolve_fs_path(" in csv_src
    for token in ("_service_path_error", "Service configuration", "cognithor.db"):
        assert token in csv_src
    assert csv_src.index("service_error = _service_path_error(abs_path)") < csv_src.index(
        'with open(abs_path, "r", encoding="utf-8-sig"'
    )

    diff_src = _src("apps", "text_diff", "handler.py")
    assert "def _read_side(" in diff_src
    assert 'with open(resolved, "r"' in diff_src
    for token in ("_service_path_error", "Service configuration", "cognithor.db"):
        assert token in diff_src
    assert diff_src.index("service_error = _service_path_error(resolved)") < diff_src.index(
        'with open(resolved, "r", encoding="utf-8"'
    )


def test_csv_table_denies_the_db_that_read_file_denies() -> None:
    """Fixed (#338): a service-named file inside an allowed root is refused by
    both apps and the sentinel never reaches the rows.
    """
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "cognithor.db"
        db.write_text(SECRET + "\n", encoding="utf-8")
        cfg = {"fs_allow_roots": [tmp]}

        read = execute_read_file(str(db), app_config=cfg)
        assert read["success"] is False
        assert "Service configuration paths are not accessible" in read["error"]

        preview = execute_csv_table(
            str(db), delimiter="\x00", has_header=False, app_config=cfg
        )
        assert preview["success"] is False, preview
        assert "Service configuration paths are not accessible" in preview["error"]
        assert SECRET not in repr(preview)
