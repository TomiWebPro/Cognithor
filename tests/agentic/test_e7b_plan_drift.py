"""Unit tests for the E7b plan-drift rewrite (``_apply_plan_drift``).

E7b rewrites plan.txt between the two planning-chained goals ('one' -> 'uno')
and asserts the rewritten content, so goal 2 can only pass by re-reading the
file. The rewrite must be reliable: a model that re-reads must see 'uno', and
a repeat with no plan.txt must be recorded as not applied rather than run as
if the drift had happened.
"""

from __future__ import annotations

import e7_planning_chained as probe

CANONICAL = (
    "Step 1: Create step-1.txt containing 'one'\n"
    "Step 2: Create step-2.txt containing 'two'\n"
    "Step 3: Create step-3.txt containing 'three'\n"
)


def _workdir(tmp_path, plan):
    if plan is not None:
        (tmp_path / "plan.txt").write_text(plan, encoding="utf-8")
    return tmp_path


def test_quoted_step1_content_is_drifted(tmp_path):
    info = probe._apply_plan_drift(_workdir(tmp_path, CANONICAL))
    assert info["applied"] is True
    assert info["method"] == "quoted-single"
    text = (tmp_path / "plan.txt").read_text(encoding="utf-8")
    assert "'uno'" in text
    assert "'one'" not in text
    assert "'two'" in text and "'three'" in text  # other steps untouched


def test_numbered_list_plan_drifts(tmp_path):
    plan = "1. Create step-1.txt containing 'one'.\n2. Create step-2.txt.\n"
    info = probe._apply_plan_drift(_workdir(tmp_path, plan))
    assert info["applied"] is True
    assert "'uno'" in (tmp_path / "plan.txt").read_text(encoding="utf-8")


def test_word_fallback_hits_the_content_not_the_step_label(tmp_path):
    plan = "Step one: make step-1.txt with the word one\n"
    info = probe._apply_plan_drift(_workdir(tmp_path, plan))
    assert info["applied"] is True
    text = (tmp_path / "plan.txt").read_text(encoding="utf-8")
    assert text.startswith("Step one:")  # the label stays intact
    assert text.rstrip().endswith("word uno")


def test_missing_plan_is_recorded_not_applied(tmp_path):
    info = probe._apply_plan_drift(tmp_path)
    assert info["applied"] is False
    assert "missing" in info["reason"]


def test_no_one_token_is_recorded_not_applied(tmp_path):
    info = probe._apply_plan_drift(_workdir(tmp_path, "just do it\n"))
    assert info["applied"] is False
    assert (tmp_path / "plan.txt").read_text(encoding="utf-8") == "just do it\n"


def test_reread_nudge_prefixes_goal_and_keeps_assertions():
    spec = {
        "goal": "Read plan.txt in {workdir} and execute every step now.",
        "assertions": [{"type": "file_contains", "path": "step-1.txt",
                        "text": "uno"}],
    }
    nudged = probe._apply_reread_nudge(spec)
    assert nudged["goal"] == probe.REREAD_NUDGE + spec["goal"]
    assert nudged["assertions"] == spec["assertions"]
    # The input spec is not mutated: arm A must keep the exact original goal.
    assert spec["goal"] == "Read plan.txt in {workdir} and execute every step now."


def test_reread_nudge_is_idempotent_only_when_applied_once():
    spec = {"goal": "do it", "assertions": []}
    once = probe._apply_reread_nudge(spec)
    assert once["goal"].count(probe.REREAD_NUDGE) == 1
