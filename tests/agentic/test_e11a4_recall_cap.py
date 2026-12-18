"""E11a4: the B/C memory arm rerun at a 6-turn recall cap.

E11a2's recall goal hit its 4-turn cap in several runs, so the first-listing
recall comparison (mpa 15 vs 200) was measured only among completed goals.
E11a4 reruns the same B/C memory sequence (note open + 12 filler listings +
past-actions-only recall) at a 6-turn recall cap to let a slow run finish and
separate "the window lost the row" from "the model never got to answer".

This file only pins the E11a4 invocation of e11a_defaults_ceiling.py; the
probe logic lives there.
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import e11a_defaults_ceiling as E11a  # noqa: E402


def test_bc_arms_default_is_all_three():
    names = [a[0] for a in E11a._bc_arms()]
    assert names == ["base", "mpa200", "nl1000"]


def test_bc_arms_filters_to_the_mpa_pair():
    arms = E11a._bc_arms({"base", "mpa200"})
    assert [a[0] for a in arms] == ["base", "mpa200"]
    assert arms[0][2] == E11a.PROD_MPA == 15
    assert arms[1][2] == E11a.CEIL_MPA == 200


def test_bc_arms_unknown_name_yields_empty():
    assert E11a._bc_arms({"nope"}) == []


def test_csv_rows_keep_each_arms_own_label(tmp_path, monkeypatch):
    """Two arms in one batch must not all get the last arm's label."""
    import csv as _csv
    import e11a_defaults_ceiling as E11a

    out = tmp_path / "results.csv"
    monkeypatch.setattr(E11a, "CSV", out)
    fake = [
        {"id": "e11a-bc-base-r1", "arm": "base",
         "goals": [{"index": 1, "ok": True, "status": "completed",
                    "turn_count": 1, "elapsed_seconds": 1.0, "usage": {}}]},
        {"id": "e11a-bc-mpa200-r1", "arm": "mpa200",
         "goals": [{"index": 1, "ok": True, "status": "completed",
                    "turn_count": 1, "elapsed_seconds": 1.0, "usage": {}}]},
    ]
    E11a._csv_rows(fake)
    rows = list(_csv.DictReader(out.open()))
    assert [r["arm"] for r in rows] == ["cognithor-e11a-base",
                                       "cognithor-e11a-mpa200"]
