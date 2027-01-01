"""sqlite_query interface render: never crash on tab params without dbPath.

Regression for the run-killing 500: `generate_sqlite_query_interface` imported
`truncate_text` only inside `if db_path:`, then used it from nested scopes
(generator expressions / f-strings) in the rows and error branches. A tab whose
params carried a result but no dbPath therefore raised NameError (or
UnboundLocalError) and aborted the whole agent run instead of rendering.
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))

from apps.sqlite_query.handler import generate_sqlite_query_interface  # noqa: E402


def test_rows_result_without_dbpath_renders():
    out = generate_sqlite_query_interface(
        {"query": "select 1"},
        result={"success": True, "columns": ["a"], "rows": [[1]]},
    )
    assert out.startswith("[sqlite_query]")
    assert "a=1" in out


def test_empty_params_with_result_renders():
    out = generate_sqlite_query_interface(
        {}, result={"success": True, "columns": ["col"], "rows": [["v"]]}
    )
    assert "col='v'" in out


def test_error_result_with_empty_dbpath_renders_capped():
    out = generate_sqlite_query_interface(
        {"dbPath": ""}, result={"success": False, "error": "x" * 500}
    )
    assert "Error:" in out
    assert "x" * 301 not in out  # error line is capped at 300 chars


def test_long_dbpath_and_alias_are_capped():
    out = generate_sqlite_query_interface(
        {"dbPath": "/" + "d" * 400 + "/x.db", "query": "select 1"},
        result={"success": True, "columns": ["c" * 300],
                "rows": [["v" * 300]]},
    )
    db_line = next(line for line in out.splitlines()
                   if line.strip().startswith("Database:"))
    assert len(db_line) < 260
    assert "c" * 300 not in out
    assert len(out) <= 8000


def test_many_rows_hit_the_line_backstop():
    rows = [[f"v{i}"] for i in range(500)]
    out = generate_sqlite_query_interface(
        {"dbPath": "x.db"}, result={"success": True, "columns": ["c"], "rows": rows}
    )
    assert len(out.splitlines()) <= 50
    assert "... and " in out
