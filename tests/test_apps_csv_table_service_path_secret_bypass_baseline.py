"""csv_table reads service-owned files that read_from_file denies (#338).

`read_from_file` applies a non-overridable service-path deny-list after
`resolve_fs_path()` (`apps/read_from_file/handler.py:_service_path_error`,
issue #182). `csv_table` goes straight from the same containment-only check to
`open()` (`apps/csv_table/handler.py:188-203`); `text_diff._read_side` does the
same. A file whose basename is a service config name (e.g. `cognithor.db`, the
JWT signing-key store) is therefore previewed as CSV by one app and refused by
the other, even when both are jailed to the same root.

Observation smokes, no live secret: structural checks pin the guard in
`read_from_file` and its absence in the two alternate readers; one functional
call reads a sentinel-named `cognithor.db` in a temp root through both apps and
READS the different outcomes. Pinned as a KNOWN BASELINE so a fix that gives
csv_table/text_diff the same service-path policy flips these. No app/_lib edits.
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


def test_csv_table_and_text_diff_have_no_service_path_guard_known_baseline() -> None:
    """KNOWN BASELINE (#338): both alternate readers open the resolved path
    with no service-owned-path policy check in between.
    """
    csv_src = _src("apps", "csv_table", "handler.py")
    assert "abs_path = resolve_fs_path(" in csv_src
    assert 'with open(abs_path, "r", encoding="utf-8-sig"' in csv_src
    for token in ("_service_path_error", "Service configuration", "cognithor.db"):
        assert token not in csv_src

    diff_src = _src("apps", "text_diff", "handler.py")
    assert "def _read_side(" in diff_src
    assert 'with open(resolved, "r"' in diff_src
    for token in ("_service_path_error", "Service configuration", "cognithor.db"):
        assert token not in diff_src


def test_csv_table_reads_the_db_that_read_file_denies_known_baseline() -> None:
    """KNOWN BASELINE (#338): a service-named file inside an allowed root is
    refused by read_from_file but previewed by csv_table, which returns the
    sentinel in its rows.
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
        assert preview["success"] is True, preview
        assert preview["path"] == str(db.resolve())
        assert any(
            SECRET in cell for row in preview["rows"] for cell in row
        ), preview["rows"]
