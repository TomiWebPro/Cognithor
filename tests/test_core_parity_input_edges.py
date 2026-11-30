"""runner <-> simulator parity smokes for command-input edges still uncovered.

agent.md (Testing rules) makes the simulator the contract: ``_dispatch`` must
accept exactly what ``AgentRunner._handle_commands_in_order`` accepts, and both
must funnel the same input to the same observable state. The sibling parity
files cover message clamp, missing-time, leading slash and note/diary coercion;
this one closes the remaining *input-form* gaps: hostile time_type values,
multiple waits (last wins), shortcut-key objects, bare-key JSON as whole input,
and the runner's injected-result/result-only contract for a pure command turn.

Observe state only (stored alarm/diary rows, returned wait value, outcome
shapes) — never the wording of a message.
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

FUTURE = "2099-01-01T00:00:00+00:00"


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
        endpoint_mgr=None,  # _handle_commands_in_order never calls the LLM
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _fresh_agent(services: dict, name: str) -> str:
    return services["agent_mgr"].create_agent(name=name).agent_id


def _drive(services: dict, agent_id: str, path: str, payload) -> None:
    """Drive a command through one of the two paths; ``payload`` is dict or raw str."""
    if path == "sim":
        dispatch(services, agent_id, payload)
    else:
        agent = services["agent_mgr"].get_agent(agent_id)
        raw = payload if isinstance(payload, str) else json.dumps(payload)
        _runner(services)._handle_commands_in_order(raw, agent, agent_id)


def _alarm_state(services: dict, agent_id: str) -> list[tuple[str, str]]:
    return [(a["message"], a["time_type"])
            for a in services["alarm_svc"].list_alarms(agent_id)]


def _diary_contents(services: dict, agent_id: str) -> list[str]:
    return [e.content for e in services["diary_svc"].list_entries(agent_id)]


def _wait_outcomes(services: dict, agent_id: str) -> int:
    """Number of structured 'finished_waiting' assistant outcomes recorded."""
    out = 0
    for r in services["past_actions_svc"].get_recent_actions(agent_id, 50):
        if r.role != "assistant":
            continue
        try:
            payload = json.loads(r.content)
        except (ValueError, TypeError):
            continue
        if payload.get("status") == "finished_waiting":
            out += 1
    return out


@pytest.mark.parametrize("bad_type", [[], {}, 5, None, "bogus"], ids=repr)
def test_hostile_time_type_coerced_to_agent_on_both_paths(bad_type) -> None:
    """A non 'agent|real' time_type must persist as 'agent' on both paths (#125)."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"parity-timetype-{path}")
                _drive(services, aid, path, {
                    "command": "set_alarm", "time": FUTURE,
                    "message": "m", "time_type": bad_type,
                })
                observed[path] = _alarm_state(services, aid)
            assert observed["sim"] == observed["run"] == [("m", "agent")]
        finally:
            stop_services(services)


def test_multiple_waits_last_wins_on_both_paths() -> None:
    """Two waits in one interaction: the last duration wins on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            batch = [
                {"command": "wait", "duration": 1},
                {"command": "wait", "duration": 3},
            ]
            sim_agent = _fresh_agent(services, "parity-waits-sim")
            results = dispatch(services, sim_agent, batch)
            waits = [r["data"] for r in results
                     if r.get("command") == "wait" and r.get("type") == "result"]
            sim_observed = (waits[-1]["duration_seconds"],
                            _wait_outcomes(services, sim_agent))

            run_agent = _fresh_agent(services, "parity-waits-run")
            agent = services["agent_mgr"].get_agent(run_agent)
            response, wait_seconds, _visible, _only = _runner(
                services)._handle_commands_in_order(
                '{"command":"wait","duration":1}'
                '{"command":"wait","duration":3}', agent, run_agent)
            run_observed = (wait_seconds, _wait_outcomes(services, run_agent))

            assert sim_observed == run_observed == (3.0, 2)
        finally:
            stop_services(services)


@pytest.mark.parametrize("command,probe", [
    ("set_alarm", lambda s, a: _alarm_state(s, a)),
    ("wait", lambda s, a: _wait_outcomes(s, a)),
    ("write_diary", lambda s, a: _diary_contents(s, a)),
], ids=["set_alarm", "wait", "write_diary"])
def test_shortcut_key_objects_accepted_on_both_paths(command, probe) -> None:
    """``{"set_alarm": {...}}`` style shortcut objects drive both paths.

    SHORTCUTS normalisation lives in the shared command_input module, so a
    human using a shortcut key must reach the same domain state as the runner.
    """
    values = {
        "set_alarm": {"time": FUTURE, "message": "shortcut"},
        "wait": {"duration": 0.25},
        "write_diary": {"content": "shortcut-entry"},
    }
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"parity-shortcut-{command}-{path}")
                _drive(services, aid, path, {command: values[command]})
                observed[path] = probe(services, aid)
            assert observed["sim"] == observed["run"]
            assert observed["run"] != [] and observed["run"] != 0
        finally:
            stop_services(services)


def test_whole_input_bare_key_json_reaches_same_alarm_state() -> None:
    """Bare-key JSON as the whole input (not embedded prose) is accepted by both."""
    raw = '{command: "set_alarm", time: "' + FUTURE + '", message: "bare"}'
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"parity-bare-{path}")
                _drive(services, aid, path, raw)
                observed[path] = _alarm_state(services, aid)
            assert observed["sim"] == observed["run"] == [("bare", "agent")]
        finally:
            stop_services(services)


def test_canonical_command_inside_bare_key_json_reaches_same_diary_state() -> None:
    """Bare-key JSON shorthand lands on the same stored state on both paths.

    Frozen core ignores slash prefixes; slash inertness is asserted elsewhere.
    """
    raw = '{command: "write_diary", content: "bare-entry"}'
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"parity-barecmd-{path}")
                _drive(services, aid, path, raw)
                observed[path] = _diary_contents(services, aid)
            assert observed["sim"] == observed["run"] == ["bare-entry"]
        finally:
            stop_services(services)


def test_pure_command_turn_yields_injected_result_without_free_response() -> None:
    """The runner exposes injected results and never writes a duplicate 'response'.

    #063/#035: a turn containing only a command with an injected result must
    report result_only=True, carry the result in visible_results, and record no
    free-form assistant past action alongside the structured one.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            agent = services["agent_mgr"].get_agent(aid)
            response, wait_seconds, visible, result_only = _runner(
                services)._handle_commands_in_order(
                '{"command":"write_diary","content":"x"}', agent, aid)
            assert wait_seconds is None
            assert result_only is True
            assert [r["command"] for r in visible] == ["write_diary"]

            assistant = [r.content for r in
                         services["past_actions_svc"].get_recent_actions(aid, 50)
                         if r.role == "assistant"]
            assert assistant
            # Every recorded outcome is a structured payload, not free text.
            for content in assistant:
                assert isinstance(json.loads(content), dict)

            response2, _w2, visible2, only2 = _runner(
                services)._handle_commands_in_order(
                'before {"command":"write_diary","content":"y"} after',
                agent, aid)
            # #509: surrounding prose is discarded exactly as the simulator's
            # embedded path does; only the structured outcomes remain.
            assert visible2 and only2 is True
            assert response2.strip() == ""
        finally:
            stop_services(services)
