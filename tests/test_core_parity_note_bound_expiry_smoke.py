"""Smoke: cross-path note-bound coercion *and expiry* across a turn boundary.

agent.md (Testing rules) makes the simulator the contract: driving the same
command through ``_dispatch`` and through ``AgentRunner._handle_commands_in_order``
must leave the same observable world. Sibling parity smokes stop at the stored
note row after a single command; none follow a model-supplied
``reset_note_lifetime`` bound across the next turn boundary, where note
lifetimes are actually ticked and expired notes lose their ``__note__`` tab.

This file closes that interaction gap for numeric-ish bounds (including an
int-coerced float and numeric string). Observations are stored row fields and
open-tab counts only — never result wording or rendered interface prose.

No product code is changed; any divergence is reported, not fixed.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (harness artifact, see siblings)."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


def _runner(services: dict) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=None,  # command handling never calls the LLM
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _turn(services: dict, aid: str, path: str, payload: dict) -> None:
    """Drive one interaction step on one path.

    ``_dispatch`` advances note lifetimes once at the start of every call, so
    the runner path advances explicitly before handing the same JSON to
    ``_handle_commands_in_order``. This mirrors the production ``run()`` turn
    boundary without needing a capture LLM endpoint.
    """
    raw = json.dumps(payload)
    if path == "sim":
        dispatch(services, aid, raw)
    else:
        services["app_tab_mgr"].advance_turn(
            aid, notes_manager=services.get("notes_manager"))
        agent = services["agent_mgr"].get_agent(aid)
        _runner(services)._handle_commands_in_order(raw, agent, aid)


def _snapshot(services: dict, aid: str, note_id: str) -> tuple:
    """(stored (bound, count) or None, open __note__ tab count)."""
    row = services["notes_manager"].get_note(note_id, aid)
    tabs = [t for t in services["app_tab_mgr"].list_open_apps(aid)
            if t.app_id == "__note__"]
    stored = None if row is None else (row["max_interactions"], row["interaction_count"])
    return (stored, len(tabs))


# (wire value, int-coerced bound the command is expected to persist)
BOUNDS = [
    (0, 0),       # falsy bound: stored as 0
    (-1, -1),     # negative bound: expires on the very next tick
    (0.0, 0),     # float zero coerces to int 0, same as 0
    (2.9, 2),     # float truncates
    ("3", 3),     # numeric string coerces
]


def _both_paths(bound, run_second_turn: bool):
    """Seed a note, reset its bound, optionally tick once more; observe both paths."""
    observed = {}
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"bound-{path}").agent_id
                note_id = services["notes_manager"].create_note(
                    aid, "T", "body", 5)
                _turn(services, aid, path, {
                    "command": "reset_note_lifetime", "note_id": note_id,
                    "max_interactions": bound,
                })
                after_reset = _snapshot(services, aid, note_id)
                after_tick = None
                if run_second_turn:
                    _turn(services, aid, path, {"command": "context"})
                    after_tick = _snapshot(services, aid, note_id)
                observed[path] = (after_reset, after_tick)
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)
    return observed


@pytest.mark.parametrize("bound, expected", BOUNDS)
def test_reset_bound_coerced_stored_value_same_on_both_paths(bound, expected) -> None:
    """The reset command persists the int-coerced bound identically on both paths."""
    observed = _both_paths(bound, run_second_turn=False)
    # parse_note_lifetime clamps into [1, cap]: a note is never born dead.
    stored = max(1, expected)
    assert observed["run"] == (((stored, 0), 1), None)


def test_negative_bound_expires_note_and_closes_tab_on_both_paths() -> None:
    """A negative bound clamps to 1 and the next tick deletes note and tab."""
    observed = _both_paths(-1, run_second_turn=True)
    assert observed["run"] == (((1, 0), 1), (None, 0))


@pytest.mark.parametrize("bound, expected", [b for b in BOUNDS if b[1] >= 0])
def test_nonnegative_bound_counted_down_one_tick_on_both_paths(bound, expected) -> None:
    """A non-negative bound is clamped to >= 1 and counted down by one tick.

    ``parse_note_lifetime`` clamps to [1, cap], so a stored 0 means one
    remaining interaction: one tick consumes it and the note/tab expire. The
    old ``or 10`` fallback in ``_check_and_delete_expired`` treated 0 as ten;
    this expectation was updated deliberately when that fallback was removed.
    """
    observed = _both_paths(bound, run_second_turn=True)
    stored = max(1, expected)
    if stored <= 1:
        assert observed["run"] == (((stored, 0), 1), (None, 0))
    else:
        assert observed["run"] == (((stored, 0), 1), ((stored, 1), 1))
