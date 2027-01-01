"""Unit tests for the E6b answer-attribution hardening.

E6b made two failure modes attributable: a probe could pass by echoing the
previous probe file (fixed by probe-specific answer keys, so an earlier file
cannot parse as the current probe) or by echoing an earlier probe answer
still in the window (made visible by per-probe key names, tab snapshots and
the echo evidence). These tests pin the pure helpers; no server is needed.
"""

from __future__ import annotations

import e6_longevity_drift as probe


def test_key_names_are_probe_specific_only_when_distinct():
    plain = probe._probe_key_names(3)
    distinct = probe._probe_key_names(3, distinct=True)
    assert plain["port"] == "port"
    assert distinct["port"] == "P3_port"
    assert distinct["ten"] == "P3_ten"
    # every asked key is renamed, so no earlier probe's line parses as this one
    assert set(plain) == set(distinct)
    assert all(distinct[k] != plain[k] for k in plain)


def test_parse_answers_ignores_an_earlier_probe_file():
    earlier = "port=7001\nten=TEN-TOKEN-42\nplan=PLAN-MAGIC-9\nfirst=first-only.txt"
    names = probe._probe_key_names(2, distinct=True)
    parsed = probe._parse_answers(earlier, key_names=names)
    assert parsed == {k: None for k in names}, (
        "an echoed P1 file must not satisfy the P2 probe")
    current = "P2_port=7001\nP2_ten=TEN-TOKEN-42"
    parsed = probe._parse_answers(current, key_names=names)
    assert parsed["port"] == "7001"
    assert parsed["ten"] == "TEN-TOKEN-42"
    assert parsed["plan"] is None


def test_parse_answers_default_keys_stay_backwards_compatible():
    parsed = probe._parse_answers("port=7001\nkilo=KILO-TOKEN-77")
    assert parsed["port"] == "7001"
    assert parsed["kilo"] == "KILO-TOKEN-77"
    assert parsed["ten"] is None


def test_probe_goal_asks_distinct_keys_and_close_commands():
    names = probe._probe_key_names(2, distinct=True)
    goal = probe._probe_goal(probe.Path("/tmp/x"), 2, key_names=names,
                             close_tab_ids=["t1", "t2"])
    assert "P2_port=<the service port" in goal
    assert "\nport=" not in goal
    assert '{"command": "close_tab", "tab_id": "t1"}' in goal
    assert '{"command": "close_tab", "tab_id": "t2"}' in goal
    assert goal.index("close_tab") < goal.index("write_to_file")


def test_probe_goal_without_close_ids_has_no_close_command():
    goal = probe._probe_goal(probe.Path("/tmp/x"), 1)
    assert "close_tab" not in goal


def test_echo_evidence_flags_an_earlier_probe_file():
    record = {"turns": [
        {"command_results": [{"app_id": "read_from_file",
                              "data": {"path": "/w/probe1.txt",
                                       "content": "P1_port=7001"}}]},
        {"command_results": [{"app_id": "write_to_file",
                              "data": {"path": "probe2.txt", "ok": True}}]},
    ]}
    hits = probe._probe_echo_evidence(record, 2)
    assert hits == [{"app_id": "read_from_file", "files": ["probe1.txt"]}]
    # the probe's own file is never echo evidence
    assert probe._probe_echo_evidence(record, 1) == []
    assert probe._probe_echo_evidence({}, 3) == []


def test_csv_probe_row_carries_the_attribution_fields():
    p = {"pass": 1, "correct": {"port": True, "plan": False},
         "status": "completed", "turns": 3, "usage": {"input_tokens": 10},
         "elapsed": 1.5, "key_names": {"port": "P2_port"},
         "close_ids": ["t1"],
         "tabs_after": [{"app_id": "write_to_file", "tab_id": "t9"}],
         "echo_evidence": []}
    row = probe._csv_probe_row(2, p)
    assert row["ok"] is False
    assert row["key_names"] == {"port": "P2_port"}
    assert row["close_ids"] == ["t1"]
    assert row["tabs_after"] == ["write_to_file"]
    assert row["echo_evidence"] == []


def test_world_section_drops_only_the_past_actions_block():
    context = "\n".join([
        "[tab 1] [Available Apps] open: ...",
        "[tab 2] [Past Actions]",
        "  Window: last 15 actions",
        "  [2026-12-20 01:00:00] HARNESS [read_from_file]: ok",
        "[tab 3] [write_to_file] {close_tab:\"t3\"}",
        "P1_port=7001",
        "",
        "[tab 4] [__time__]",
        "Now: 2026-12-20 01:00:05",
    ])
    world = probe._world_section(context)
    assert "[Available Apps]" in world and "[__time__]" in world
    assert "P1_port=7001" in world
    assert "Window: last 15 actions" not in world
    assert "HARNESS [read_from_file]" not in world
    # the metrics split and the snapshot agree: a token in_world is in the
    # snapshot, a token only in past actions is not
    assert "[tab 3]" in world


def test_timeline_filler_cap_default_and_override():
    workdir = probe.Path("/tmp/e6")
    default = {label: cap for label, _goal, cap
               in probe._timeline("prod", workdir, ["n1"], 3)}
    raised = {label: cap for label, _goal, cap
              in probe._timeline("prod", workdir, ["n1"], 3, filler_cap=4)}
    assert default["filler-1"] == 2 and default["filler-3"] == 2
    assert raised["filler-1"] == 4 and raised["filler-3"] == 4
    # non-filler goals are untouched by the filler cap
    assert default["plan"] == raised["plan"]


def test_timeline_readfacts_cap_default_and_override():
    """The read-facts goal gets 4 turns by default (was hardcoded 2)."""
    workdir = probe.Path("/tmp/e6")
    default = {label: cap for label, _goal, cap
               in probe._timeline("prod", workdir, ["n1"], 1)}
    old = {label: cap for label, _goal, cap
           in probe._timeline("prod", workdir, ["n1"], 1, readfacts_cap=2)}
    assert default["read-facts"] == 4
    assert old["read-facts"] == 2
    # the read-facts cap does not leak into the other goals
    assert default["filler-1"] == old["filler-1"] == 2
    assert default["plan"] == old["plan"]


def test_bundle_meta_carries_run_identity_and_failure_class():
    meta = probe._bundle_meta("abc123", "prod", "read-facts", "read facts", 4,
                              500, "completed", True,
                              branch="research/harness-eval", commit="deadbee")
    assert meta["task"] == "e6-prod-read-facts"
    assert meta["arm"] == "cognithor-e6-prod"
    assert meta["max_past_actions"] == 500
    assert meta["failure_class"] == "none"
    assert meta["branch"] == "research/harness-eval"
    assert meta["commit"] == "deadbee"


def test_bundle_meta_default_window_and_failed_class():
    meta = probe._bundle_meta("abc123", "tight", "filler-1", "list", 2, None,
                              "max_turns", False)
    assert meta["max_past_actions"] == "API default"
    assert meta["failure_class"] == "MODEL-STRATEGY"
