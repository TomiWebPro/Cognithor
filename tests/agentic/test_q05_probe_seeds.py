"""Seed/assertion consistency for the Q05 tool-selection probe.

Each micro-task's expected answer must be the unique deterministic result of
its seeded workdir, so a pass can only mean the agent computed the right value.
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import q05_tool_selection_probe as probe  # noqa: E402


def _task(task_id):
    return next(t for t in probe.MICRO if t["id"] == task_id)


def test_grep_symbol_unique_and_line():
    lines = probe._SRC_BETA.splitlines()
    hits = [(i + 1) for i, line in enumerate(lines) if "def compute_rebate" in line]
    assert hits == [8]
    task = _task("q05-grep-symbol")
    assert task["assertions"][0]["text"] == "src/beta.py:8"


def test_sqlite_eu_total():
    task = _task("q05-sqlite-eu")
    total = sum(a for region, a in task["sqlite"] if region == "EU")
    assert f"{total:.2f}" == "1234.56"
    assert task["assertions"][0]["text"] == "1234.56"
    assert any(region != "EU" for region, _ in task["sqlite"])


def test_yaml_seed_has_exactly_two_yaml_files():
    task = _task("q05-find-yaml")
    yaml = sorted(p for p in task["seed"] if p.endswith(".yaml"))
    assert yaml == ["conf/app.yaml", "conf/sub/db.yaml"]
    texts = [a["text"] for a in task["assertions"]]
    assert texts == yaml


def test_csv_failed_count_is_thirteen():
    rows = probe._csv_seed().splitlines()[1:]
    assert len(rows) == 200
    assert sum(1 for row in rows if row.split(",")[2] == "FAILED") == 13
    assert _task("q05-csv-failcount")["assertions"][0]["text"] == "13"


def test_diff_changed_line_unique():
    old = probe._OLD_TXT.splitlines()
    new = probe._NEW_TXT.splitlines()
    assert len(old) == len(new)
    changed = [(o, n) for o, n in zip(old, new) if o != n]
    assert changed == [("value=10", "value=12")]
    assert probe._NEW_TXT.count("value=12") == 1
