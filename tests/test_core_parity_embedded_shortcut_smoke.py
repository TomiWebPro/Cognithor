"""Parity: shortcut-key objects inside free-form text reach both command paths.

``core.agent.command_input.normalize_item`` is applied by ``_dispatch`` to
structured items *and* by ``_extract_embedded_commands`` to JSON blocks found in
plain text; ``AgentRunner._handle_commands_in_order`` applies it to every brace
block it scans. Sibling smokes pin the shortcut form as a whole input and
canonical names in embedded prose, but no test drives a *shortcut-key object*
embedded in prose through both paths. A human who types ``plan {"set_alarm":
{...}} done`` must leave the same world whether rehearsed or executed.

Observations are stored domain rows (alarm/message, note, diary) and the fact
that the surrounding prose is left behind — never result or interface wording.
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


class _ScriptedEndpoint:
    """Command handling never calls the LLM; supply a minimal chat surface."""

    tracker = None

    def chat(self, messages, **kwargs):
        return "ok", None

    def record_run(self, **kwargs):
        pass


def _runner(services: dict) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=_ScriptedEndpoint(),
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _drive(services: dict, agent_id: str, path: str, raw: str) -> str:
    """Return the text left after command consumption on either path."""
    if path == "sim":
        dispatch(services, agent_id, raw)
        return ""  # _dispatch works on parsed items; prose is not echoed back
    agent = services["agent_mgr"].get_agent(agent_id)
    response, _wait, _visible, _only = _runner(services)._handle_commands_in_order(
        raw, agent, agent_id)
    return response


def _domain_state(services: dict, agent_id: str) -> tuple:
    """State the embedded commands could have mutated (ids excluded)."""
    return (
        [(a["alarm_time"], a["time_type"], a["message"])
         for a in services["alarm_svc"].list_alarms(agent_id)],
        [(n["title"], n["content"])
         for n in services["notes_manager"].list_notes(agent_id)],
        [e.content for e in services["diary_svc"].list_entries(agent_id)],
    )


def test_embedded_shortcut_commands_leave_same_state() -> None:
    """A shortcut object in prose sets alarms/notes/diary on both paths."""
    raw = (
        "plan "
        + json.dumps({"set_alarm": {"time": FUTURE, "message": "probe"}})
        + " then "
        + json.dumps({"create_note": {"title": "t", "content": "c"}})
        + " and "
        + json.dumps({"write_diary": {"content": "d"}})
        + " done"
    )
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"embed-shortcut-{path}").agent_id
                residual = _drive(services, aid, path, raw)
                observed[path] = (_domain_state(services, aid), residual)
            assert observed["sim"][0] == observed["run"][0]
            expected = (
                [(FUTURE, "agent", "probe")], [("t", "c")], ["d"],
            )
            assert observed["run"][0] == expected
            # #509: the simulator records no prose for embedded commands; the
            # runner now discards the surrounding prose too.
            assert observed["run"][1] == ""
            rows = [r.content for r in
                    services["past_actions_svc"].get_recent_actions(aid, 50)]
            assert not any("plan" in c or "done" in c for c in rows)
        finally:
            stop_services(services)


def test_embedded_shortcut_with_clean_error_leaves_domain_unchanged() -> None:
    """A rejected shortcut object in prose creates nothing on either path."""
    raw = "before " + json.dumps({"set_alarm": {"message": "no-time"}}) + " after"
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"embed-reject-{path}").agent_id
                _drive(services, aid, path, raw)
                observed[path] = _domain_state(services, aid)
            assert observed["sim"] == observed["run"] == ([], [], [])
        finally:
            stop_services(services)
