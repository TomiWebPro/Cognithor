"""Runner <-> simulator parity for the two untested ``list_diary`` branches.

The sibling parity files cover ``write_diary`` coercion and a plain
``list_diary`` round-trip, but never the command's two parameter-driven
branches: the optional ``date`` filter and the bounded payload for long entry
content. Per agent.md the simulator is the contract, so a human driving
either branch through ``_dispatch`` or ``AgentRunner`` must observe the same
stored result shape.

Compare only structure we control (entry count, content length, the truncation
flag) — never the wording of a result.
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


def _list_diary(services: dict, agent_id: str, path: str, payload: dict) -> list[dict]:
    """Return the ``entries`` list produced by one path's list_diary command."""
    if path == "sim":
        results = dispatch(services, agent_id, payload)
        data = [r["data"] for r in results
                if r.get("command") == "list_diary" and r.get("type") == "result"]
        assert len(data) == 1
        return data[0]["entries"]
    agent = services["agent_mgr"].get_agent(agent_id)
    _response, _wait, visible, _only = _runner(services)._handle_commands_in_order(
        json.dumps(payload), agent, agent_id)
    results = [r["data"] for r in visible if r.get("command") == "list_diary"]
    assert len(results) == 1
    return results[0]["entries"]


def test_list_diary_date_filter_same_entries_on_both_paths() -> None:
    """A ``date`` that matches, and one that does not, yield the same rows."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"diary-date-{path}")
                services["diary_svc"].append_diary(aid, "alpha")
                own_date = services["diary_svc"].list_entries(aid)[0].date
                observed[path] = (
                    [e["content"] for e in _list_diary(
                        services, aid, path, {"command": "list_diary", "date": own_date})],
                    [e["content"] for e in _list_diary(
                        services, aid, path,
                        {"command": "list_diary", "date": "1900-01-01"})],
                )
            assert observed["sim"] == observed["run"] == (["alpha"], [])
        finally:
            stop_services(services)


def test_list_diary_long_content_bounded_same_on_both_paths() -> None:
    """An entry over the content cap is capped identically in both payloads."""
    from core.diary.diary_service import LIST_DIARY_CONTENT_CAP

    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"diary-long-{path}")
                services["diary_svc"].append_diary(aid, "L" * (LIST_DIARY_CONTENT_CAP + 500))
                entries = _list_diary(services, aid, path, {"command": "list_diary"})
                assert len(entries) == 1
                content = entries[0]["content"]
                observed[path] = (len(content), content.endswith("[truncated]"))
            assert observed["sim"] == observed["run"]
            assert observed["run"] == (
                LIST_DIARY_CONTENT_CAP + len("\n...[truncated]"), True)
        finally:
            stop_services(services)
