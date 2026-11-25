"""Cross-input parity smokes: escaped JSON, whitespace time, mixed slash blocks,
coerced note/diary params.

agent.md rule 3 makes the simulator the contract: ``_dispatch`` and production
``AgentRunner._handle_commands_in_order`` must accept the same wire forms and
leave the same observable state. Siblings pin each input family in isolation;
this file drives the seams where two normalizations meet:

* whole-input quote unescaping followed by the alarm message clamp;
* a truthy-but-unparseable (whitespace-only) time on the missing-time
  past-action branches of ``set_alarm`` / ``wait_until``;
* a rejected leading-slash block followed by a canonical sibling in one
  free-form text (the two scanners skip rejected blocks differently);
* falsy note titles and a coerced diary body flowing into the bounded
  ``list_diary`` payload.

Observations are state we supplied — stored alarm/note/diary rows and parsed
outcome payloads — never the wording of a rendered response. Alarm ids are
random per set, so they are normalized out before comparing outcomes.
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


def _drive(services: dict, aid: str, path: str, payload) -> object:
    """Drive a dict/list payload or a raw string on one path."""
    if path == "sim":
        return dispatch(services, aid, payload)
    raw = payload if isinstance(payload, str) else json.dumps(payload)
    agent = services["agent_mgr"].get_agent(aid)
    return _runner(services)._handle_commands_in_order(raw, agent, aid)


def _alarm_messages(services: dict, aid: str) -> list[str]:
    return [a["message"] for a in services["alarm_svc"].list_alarms(aid)]


def _assistant_outcomes(services: dict, aid: str) -> list[dict]:
    outcomes = []
    for row in services["past_actions_svc"].get_recent_actions(aid, 50):
        if row.role != "assistant":
            continue
        try:
            outcomes.append(json.loads(row.content))
        except (ValueError, TypeError):
            outcomes.append(row.content)
    return outcomes


def _without_alarm_id(payloads: list) -> list:
    return [
        {k: v for k, v in p.items() if k != "alarm_id"} if isinstance(p, dict) else p
        for p in payloads
    ]


def _result_data(returned, command: str) -> dict:
    """Read an in-turn result payload from either dispatch path's return."""
    results = returned[2] if isinstance(returned, tuple) else returned
    for r in results:
        if r.get("command") == command and isinstance(r.get("data"), dict):
            return r["data"]
    raise AssertionError(f"no result payload for {command!r} in {returned!r}")


def _diary_contents(services: dict, aid: str) -> list[str]:
    return [e.content for e in services["diary_svc"].list_entries(aid)]


def test_escaped_whole_input_clamp_same_state() -> None:
    """A whole input with every JSON quote escaped still clamps identically."""
    payload = {"command": "set_alarm", "time": FUTURE, "message": "x" * 700}
    raw = json.dumps(payload).replace('"', '\\"')  # {\"command\": \"set_alarm\", ...}
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"escaped-clamp-{path}")
                _drive(services, aid, path, raw)
                outcomes = _assistant_outcomes(services, aid)
                observed[path] = (
                    _alarm_messages(services, aid),
                    [len(p["message"]) for p in outcomes
                     if isinstance(p, dict) and isinstance(p.get("message"), str)],
                )
            assert observed["sim"] == observed["run"] == (["x" * 500], [500])
        finally:
            stop_services(services)


@pytest.mark.parametrize("command", ["set_alarm", "wait_until"])
def test_whitespace_only_time_same_assistant_outcome(command: str) -> None:
    """A truthy whitespace time takes the same clean error branch on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"ws-time-{command}-{path}")
                _drive(services, aid, path, {
                    "command": command, "time": "   ", "message": "m",
                })
                observed[path] = (
                    _assistant_outcomes(services, aid),
                    len(services["alarm_svc"].list_alarms(aid)),
                )
            assert observed["sim"] == observed["run"]
            assert observed["run"][0] and "error" in observed["run"][0][-1]
            assert observed["run"][1] == 0
        finally:
            stop_services(services)


def test_slash_then_canonical_sibling_embedded_same_state() -> None:
    """A rejected slash block does not disturb the canonical sibling beside it."""
    slash = json.dumps({"command": "/set_alarm", "time": FUTURE, "message": "slash"})
    kept = json.dumps({"command": "set_alarm", "time": FUTURE, "message": "kept"})
    raw = f"plan {slash} then {kept} done"
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"slash-sibling-{path}")
                _drive(services, aid, path, raw)
                observed[path] = (
                    _alarm_messages(services, aid),
                    _without_alarm_id(_assistant_outcomes(services, aid)),
                )
            assert observed["sim"] == observed["run"]
            assert observed["run"][0] == ["kept"]
        finally:
            stop_services(services)


@pytest.mark.parametrize("title", [False, 0])
def test_edit_note_falsy_title_same_stored_note(title) -> None:
    """A falsy non-string edit title is bound to the same stored note on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"edit-title-{path}")
                note_id = services["notes_manager"].create_note(
                    aid, "orig-title", "orig-body")
                _drive(services, aid, path, {
                    "command": "edit_note", "note_id": note_id,
                    "content": "new", "title": title,
                })
                row = services["notes_manager"].get_note(note_id, aid)
                observed[path] = (row["title"], row["content"])
            assert observed["sim"] == observed["run"]
            assert observed["run"][1] == "new"
        finally:
            stop_services(services)


def test_coerced_long_diary_through_list_same_state() -> None:
    """A coerced oversized diary body is truncated by the same shared payload."""
    batch = [
        {"command": "write_diary", "content": ["L" * 2100]},
        {"command": "list_diary"},
    ]
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            def _view(ret):
                data = _result_data(ret, "list_diary")
                return (
                    data["total_count"],
                    data["truncated"],
                    [len(e["content"]) for e in data["entries"]],
                    [e["content"].endswith("[truncated]") for e in data["entries"]],
                )

            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"diary-coerce-list-{path}")
                returned = _drive(services, aid, path, batch)
                observed[path] = (
                    [len(c) for c in _diary_contents(services, aid)],
                    _view(returned),
                )
            assert observed["sim"] == observed["run"]
            assert observed["run"][0][0] > 2000
        finally:
            stop_services(services)
