"""Embedded free-form command parity for the four owned core commands.

The sibling parity files drive structured payloads (``test_core_parity.py``),
the full runner turn with bare concatenated JSON (``test_core_parity_full_turn.py``)
or embedded note/open/close shortcuts (``test_core_parity_state.py``). None of
them drives the *embedded free-form text* shape the production model actually
emits — surrounding prose with a brace block inside, e.g.
``thinking {"command": "set_alarm", ...} done``. That shape takes a different
code path on each side: the simulator's ``_extract_embedded_commands`` +
``_parse_json_block(fix_keys=True)`` and the runner's brace scanner in
``_handle_commands_in_order``. agent.md rule 3 requires that both accept the
same commands and leave the same state, so this file closes that gap for the
owned cases: set_alarm message clamp, missing-time past-action handling,
canonical command names and note/diary param coercion.

As everywhere else in this department, assertions are on state we supplied
(stored alarm/note/diary rows, presence of a clean error outcome) — never on
the wording of a result. The open #155 drift (simulator omits the missing-time
assistant past action) is observed on each path, not papered over.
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
        endpoint_mgr=None,  # command handling never calls the LLM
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


def _run(services: dict, agent_id: str, text: str):
    agent = services["agent_mgr"].get_agent(agent_id)
    return _runner(services)._handle_commands_in_order(text, agent, agent_id)


def _alarm_messages(services: dict, agent_id: str) -> list[str]:
    return [a["message"] for a in services["alarm_svc"].list_alarms(agent_id)]


def _note_states(services: dict, agent_id: str) -> list[tuple]:
    return [(n["title"], n["content"]) for n in services["notes_manager"].list_notes(agent_id)]


def _diary_contents(services: dict, agent_id: str) -> list[str]:
    return [e.content for e in services["diary_svc"].list_entries(agent_id)]


def _assistant_errors(services: dict, agent_id: str) -> list[dict]:
    errors = []
    for r in services["past_actions_svc"].get_recent_actions(agent_id, 50):
        if r.role != "assistant":
            continue
        try:
            payload = json.loads(r.content)
        except (ValueError, TypeError):
            continue
        if isinstance(payload, dict) and "error" in payload:
            errors.append(payload)
    return errors


def test_embedded_set_alarm_message_clamp_same_state() -> None:
    """A 700-char message in an embedded block is stored clamped on both paths."""
    text = ('planning {"command": "set_alarm", "time": "%s", "message": "%s"} done'
            % (FUTURE, "x" * 700))
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path, drive in (("sim", dispatch), ("run", _run)):
                aid = _fresh_agent(services, f"embedded-clamp-{path}")
                drive(services, aid, text)
                observed[path] = [len(m) for m in _alarm_messages(services, aid)]
            assert observed["sim"] == observed["run"] == [500]
        finally:
            stop_services(services)


def test_embedded_set_alarm_missing_time_clean_error_both_paths() -> None:
    """Missing time is a clean, observable error and creates no alarm on either path.

    #155 is still open: the runner records the error as an assistant past action
    while the simulator only surfaces it as a result. Both are observed here
    without asserting the rows already match.
    """
    text = 'thinking {"command":"set_alarm"} done'
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            for path, drive in (("sim", dispatch), ("run", _run)):
                aid = _fresh_agent(services, f"embedded-notime-{path}")
                results = drive(services, aid, text)
                if path == "sim":
                    assert any(
                        r.get("type") == "error"
                        and isinstance(r.get("data"), dict)
                        and "error" in r["data"]
                        for r in results
                    )
                else:
                    assert _assistant_errors(services, aid)
                assert _alarm_messages(services, aid) == []
        finally:
            stop_services(services)


def test_embedded_create_note_same_state() -> None:
    """A canonical embedded command reaches the same stored note on both paths.

    Frozen core ignores slash prefixes; slash inertness is asserted elsewhere.
    """
    text = 'thinking {"command":"create_note","title":"Embedded","content":"body"} done'
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path, drive in (("sim", dispatch), ("run", _run)):
                aid = _fresh_agent(services, f"embedded-note-{path}")
                drive(services, aid, text)
                observed[path] = _note_states(services, aid)
            assert observed["sim"] == observed["run"] == [("Embedded", "body")]
        finally:
            stop_services(services)


def test_embedded_note_diary_param_coercion_same_state() -> None:
    """Bare-key note/diary blocks with omitted/numeric params coerce identically."""
    text = (
        'thinking {command: "create_note", title: "Coerce"} done'
        ' | thinking {command: "write_diary", content: 12345} done'
    )
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path, drive in (("sim", dispatch), ("run", _run)):
                aid = _fresh_agent(services, f"embedded-coerce-{path}")
                drive(services, aid, text)
                observed[path] = (_note_states(services, aid), _diary_contents(services, aid))
            assert observed["sim"] == observed["run"] == (
                [("Coerce", "")], ["12345"],
            )
        finally:
            stop_services(services)
