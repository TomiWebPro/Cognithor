"""Regression smoke for #246: bare-key repair must preserve string values.

The shared fixer runs before both simulator and runner parsing. A comma followed
by ``word:`` inside ordinary prose is not an object key, so rewriting it makes a
valid command disappear. Drive the same structured and embedded inputs through
both dispatch paths and observe the stored note plus assistant outcomes.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, result_of, stop_services
from core.agent.command_input import fix_json_keys
from core.agent.runner import AgentRunner
from log_service import DbLogHandler

CONTENT = "hello,world: yes"
PAYLOAD = {"command": "create_note", "title": "t", "content": CONTENT}
RAW = json.dumps(PAYLOAD)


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
        endpoint_mgr=None,
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def test_bare_key_repair_preserves_comma_colon_inside_strings() -> None:
    raw = '{command: "create_note", title: "t", content: "hello,world: yes"}'
    assert json.loads(fix_json_keys(raw)) == PAYLOAD


@pytest.mark.parametrize(
    "raw",
    [RAW, "Before " + RAW + " after"],
    ids=["structured", "embedded"],
)
def test_comma_colon_content_reaches_note_on_both_paths(raw: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"string-value-{path}"
                ).agent_id
                if path == "sim":
                    results = dispatch(services, aid, raw)
                    outcome = result_of(results, "create_note")
                else:
                    agent = services["agent_mgr"].get_agent(aid)
                    response, _, visible, _ = _runner(services)._handle_commands_in_order(
                        raw, agent, aid
                    )
                    outcome = next(
                        item["data"] for item in visible
                        if item.get("command") == "create_note"
                    )
                    assert RAW not in response

                assert outcome["success"] is True
                notes = [
                    (note["title"], note["content"])
                    for note in services["notes_manager"].list_notes(aid)
                ]
                assert notes == [("t", CONTENT)]
                assistant_rows = [
                    row.content
                    for row in services["past_actions_svc"].get_recent_actions(aid, 50)
                    if row.role == "assistant"
                ]
                assert not any(RAW in content for content in assistant_rows)
                observed[path] = notes

            assert observed["sim"] == observed["run"] == [("t", CONTENT)]
        finally:
            stop_services(services)
