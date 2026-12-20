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


# --------------------------------------------------------------------------
# E11a4b: closing the listing tabs before the recall + token split
# --------------------------------------------------------------------------
class _Resp:
    status_code = 200


class _FakeClient:
    def __init__(self):
        self.calls = []

    def call(self, method, path, **kw):
        self.calls.append((method, path))
        if method == "POST" and path.endswith("/runs"):
            return _Resp(), {"run_id": "run-1", "status": "completed",
                             "turn_count": 1}
        if method == "GET" and "/runs/" in path:
            return _Resp(), {"status": "completed", "turn_count": 1}
        if method == "GET" and path.endswith("/context"):
            return _Resp(), {"context": ""}
        return _Resp(), {}


def test_token_split_separates_past_action_rows_from_world():
    ctx = "\n".join([
        "  [2026-12-19 00:00:00] list_directory -> ephemeral-oldest.txt keep.txt",
        '[tab 3] [list_directory] ephemeral-oldest.txt {close_tab:"t3"}',
        "  [2026-12-19 00:00:01] write_to_file -> ok",
    ])
    assert E11a._token_split(ctx) == {"past_actions": 1, "world": 1}


def test_token_split_counts_nothing_when_token_absent():
    assert E11a._token_split("[tab 1] [note] hello") == {
        "past_actions": 0, "world": 0}


def test_close_listing_tabs_without_tabs_is_a_noop():
    client = _FakeClient()
    step = E11a._close_listing_tabs(client, "agent-1", "[tab 1] [note] hi")
    assert step["status"] == "no-tabs"
    assert step["tab_ids"] == []
    assert client.calls == []


def test_close_listing_tabs_closes_every_listing_tab_only():
    ctx = "\n".join([
        '[tab 3] [list_directory] a b {close_tab:"t3"}',
        '[tab 7] [list_directory] c {close_tab:"t7"}',
        '[tab 9] [note] keep me {close_tab:"t9"}',
    ])
    client = _FakeClient()
    step = E11a._close_listing_tabs(client, "agent-1", ctx, attempt=2)
    assert step["tab_ids"] == ["t3", "t7"]
    assert step["command"] == (
        '[{"command":"close","tab_id":"t3"},{"command":"close","tab_id":"t7"}]')
    assert step["attempt"] == 2
    assert step["goal"]["index"] == 0
    assert step["status"] == "completed"


def test_close_listing_tabs_single_tab_command():
    ctx = '[tab 3] [list_directory] a {close_tab:"t3"}'
    step = E11a._close_listing_tabs(_FakeClient(), "agent-1", ctx)
    assert step["command"] == '{"command":"close","tab_id":"t3"}'


def test_csv_rows_prefer_the_arm_label(tmp_path, monkeypatch):
    import csv as _csv
    import e11a_defaults_ceiling as E11a

    out = tmp_path / "results.csv"
    monkeypatch.setattr(E11a, "CSV", out)
    fake = [{"id": "e11a-bc-base-r1", "arm": "base",
             "arm_label": "cognithor-e11a4b-base-cap6",
             "goals": [{"index": 1, "ok": True, "status": "completed",
                        "turn_count": 1, "elapsed_seconds": 1.0,
                        "usage": {}}]}]
    E11a._csv_rows(fake)
    rows = list(_csv.DictReader(out.open()))
    assert rows[0]["arm"] == "cognithor-e11a4b-base-cap6"
