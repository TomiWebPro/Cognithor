"""Unit tests for the E17 probe's env-label truthfulness (queue item 38).

The first E17 summaries recorded `env_knobs.wrap_up_hint: "generic"` for the
explicit arm because the probe snapshotted its own caller environment, not the
server's. These tests pin the fix: knob values come only from the server
process (or an explicit --arm-env claim), never from the probe's own env, only
the two knob keys are ever extracted, and the label is cross-checked against
the hint text rendered in the saved context.
"""

from __future__ import annotations

import logging
import os
from unittest.mock import patch

import pytest

import e17_wrapup_hint_ab as probe


# --- env snapshot -----------------------------------------------------------


def test_environ_blob_keeps_only_knob_keys():
    blob = (b"PATH=/usr/bin\0COGNITHOR_WRAP_UP_HINT=explicit\0"
            b"OPENAI_API_KEY=sk-should-never-surface\0"
            b"COGNITHOR_WRAP_UP_TURNS_LEFT=4\0")
    env = probe._parse_environ_blob(blob)
    assert env == {"COGNITHOR_WRAP_UP_HINT": "explicit",
                   "COGNITHOR_WRAP_UP_TURNS_LEFT": "4"}
    assert "sk-should-never-surface" not in repr(env)


def test_env_knobs_never_reads_the_probes_own_environment(monkeypatch):
    # The regression: the caller exported the knob, the server had the default.
    monkeypatch.setenv("COGNITHOR_WRAP_UP_HINT", "explicit")
    monkeypatch.setenv("COGNITHOR_WRAP_UP_TURNS_LEFT", "4")
    monkeypatch.setattr(probe, "_listening_pid", lambda port: None)
    knobs = probe._env_knobs()
    assert knobs["source"] == "unavailable"
    assert knobs["wrap_up_hint"] is None
    assert knobs["wrap_up_turns_left"] is None


def test_env_knobs_from_server_env_marks_set_vs_default(monkeypatch):
    monkeypatch.setattr(probe, "_listening_pid", lambda port: 4242)
    monkeypatch.setattr(probe, "_server_env", lambda pid, keys=probe.KNOB_KEYS: {
        "COGNITHOR_WRAP_UP_HINT": "explicit"})
    knobs = probe._env_knobs()
    assert knobs["source"] == "server-proc-env"
    assert knobs["server_pid"] == 4242
    assert knobs["wrap_up_hint"] == "explicit"
    assert knobs["wrap_up_hint_set"] is True
    # Unset in the server env = the production default, flagged as not set.
    assert knobs["wrap_up_turns_left"] == "2"
    assert knobs["wrap_up_turns_left_set"] is False


def test_env_knobs_unreadable_server_env_is_unavailable_not_default(monkeypatch):
    monkeypatch.setattr(probe, "_listening_pid", lambda port: 4242)
    monkeypatch.setattr(probe, "_server_env", lambda pid, keys=probe.KNOB_KEYS: None)
    knobs = probe._env_knobs()
    assert knobs["source"] == "server-proc-env"
    assert knobs["wrap_up_hint"] is None


def test_env_knobs_arm_env_override_drops_unknown_keys():
    knobs = probe._env_knobs(override=probe._parse_arm_env(
        "COGNITHOR_WRAP_UP_HINT=explicit,COGNITHOR_WRAP_UP_TURNS_LEFT=4,"
        "OPENAI_API_KEY=sk-nope"))
    assert knobs["source"] == "arm-env-arg"
    assert knobs["wrap_up_hint"] == "explicit"
    assert knobs["wrap_up_turns_left"] == "4"
    assert "OPENAI_API_KEY" not in knobs


# --- context cross-check ----------------------------------------------------


def _knobs(hint, turns):
    return {"source": "server-proc-env", "server_pid": 1,
            "wrap_up_hint": hint, "wrap_up_hint_set": True,
            "wrap_up_turns_left": str(turns), "wrap_up_turns_left_set": True}


def test_cross_check_confirms_a_truthful_label():
    context = ("past actions:\nHARNESS: 4 turns left: stop reading; "
               "write the deliverable and finish now\n")
    check = probe._context_hint_check(context, _knobs("explicit", 4), True, 2)
    assert check["expected_text"] == (
        "4 turns left: stop reading; write the deliverable and finish now")
    assert check["found_in_context"] is True
    assert check["other_wording_in_context"] is None
    assert check["label_truthful"] is True


def test_cross_check_flags_the_wrong_wording():
    # The exact E17 failure shape: labelled explicit, server rendered generic.
    context = ("HARNESS: 2 turns left: if the goal is done, reply with the "
               "final answer now\n")
    check = probe._context_hint_check(context, _knobs("explicit", 2), True, 2)
    assert check["found_in_context"] is False
    assert check["other_wording_in_context"] == "generic"
    assert check["label_truthful"] is False


def test_cross_check_flags_the_wrong_turns_left():
    context = ("HARNESS: 2 turns left: if the goal is done, reply with the "
               "final answer now\n")
    check = probe._context_hint_check(context, _knobs("generic", 4), True, 4)
    assert check["found_in_context"] is False
    assert check["label_truthful"] is False


def test_cross_check_is_undecidable_not_true_without_evidence():
    knobs = _knobs("explicit", 2)
    assert probe._context_hint_check("", knobs, True, 2)["label_truthful"] is None
    assert probe._context_hint_check("x", knobs, False, 2)["label_truthful"] is None
    unavailable = dict(knobs, wrap_up_hint=None)
    assert probe._context_hint_check("x", unavailable, True, 2)[
        "label_truthful"] is None


def test_cross_check_undecidable_when_hint_fired_on_the_last_turn():
    # E17b t4 r5: run ended exactly when the hint fired -> no context ever
    # rendered it; the label must not be called false on that evidence.
    knobs = _knobs("explicit", 4)
    check = probe._context_hint_check("x", knobs, True, 4, turns_after_hint=0)
    assert check.get("hint_on_last_turn") is True
    assert check["found_in_context"] is None
    assert check["label_truthful"] is None


# --- parity with the runner's real hint text --------------------------------


@pytest.fixture()
def _isolate_db_log_handlers():
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = []
    try:
        yield
    finally:
        root.handlers = saved


@pytest.mark.parametrize("mode", ["generic", "explicit"])
@pytest.mark.parametrize("turns", [2, 4])
def test_hint_text_mirrors_the_runner(_isolate_db_log_handlers, mode, turns):
    from core.agent.runner import _wrap_up_hint_text

    env = {"COGNITHOR_WRAP_UP_HINT": mode}
    with patch.dict(os.environ, env):
        expected = _wrap_up_hint_text(turns)
    knobs = _knobs(mode, turns)
    assert probe._expected_hint_text(knobs, 2) == expected
