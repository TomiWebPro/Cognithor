"""Scoped human-action gateway for communication parity, backend half (#354).

Issue #354: the agent's communication tools had no human UI equivalent. The
frontend half lives in Cognithorin (composer + action gateway per
ACHIEVING_VISION.md §8); this is the backend half: a scoped action route that
drives allowlisted messaging ops through the exact agent path (install/enable
gate, handler execute, config injection, tab-ops funnel, past-action
provenance). Non-communication tools stay agent-only; destructive ops are
excluded from the human subset.
"""

from __future__ import annotations

import asyncio
import logging
import tempfile
from pathlib import Path

import pytest
from fastapi import HTTPException

from app_check import install_app, make_services, stop_services
from log_service import DbLogHandler


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


def _run(fn, **kwargs):
    return asyncio.run(fn(**kwargs))


def test_gateway_scope_is_communication_only() -> None:
    """Only the messaging subset is human-drivable; everything else is 403."""
    from api_service.routers import apps_router

    assert set(apps_router.HUMAN_ACTION_ALLOWLIST) == {"agent_mail", "agent_chat"}
    assert "delete" not in apps_router.HUMAN_ACTION_ALLOWLIST["agent_mail"]
    assert "clear" not in apps_router.HUMAN_ACTION_ALLOWLIST["agent_mail"]
    assert "clear" not in apps_router.HUMAN_ACTION_ALLOWLIST["agent_chat"]


def test_human_poll_matches_agent_poll_state() -> None:
    """A human poll and an agent poll observe the same bus state."""
    from api_service.routers import apps_router
    from app_check import dispatch, result_of

    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "agent_chat")
            agent = services["agent_mgr"].get_agent(aid)
            kw = {
                "agent_mgr": services["agent_mgr"],
                "agent_app_mgr": services["agent_app_mgr"],
                "app_tab_mgr": services["app_tab_mgr"],
                "past_actions_svc": services["past_actions_svc"],
                "time_svc": services["time_svc"],
            }
            human = _run(apps_router.run_human_action, agent_id=aid,
                         app_id="agent_chat", action="poll",
                         payload={}, _="tester", **kw)
            agent_result = result_of(dispatch(services, aid, {
                "command": "execute", "app_id": "agent_chat",
                "action": {"op": "poll"},
            }), "execute")
            assert human["success"] is True
            assert human.get("new_count", human.get("unread_count")) == \
                agent_result.get("new_count", agent_result.get("unread_count"))
        finally:
            stop_services(services)


def test_human_send_lands_in_agent_inbox() -> None:
    """A human-sent message is visible to the agent through its own inbox."""
    from api_service.routers import apps_router
    from app_check import dispatch, result_of

    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "agent_mail")
            kw = {
                "agent_mgr": services["agent_mgr"],
                "agent_app_mgr": services["agent_app_mgr"],
                "app_tab_mgr": services["app_tab_mgr"],
                "past_actions_svc": services["past_actions_svc"],
                "time_svc": services["time_svc"],
            }
            sent = _run(apps_router.run_human_action, agent_id=aid,
                        app_id="agent_mail", action="send",
                        payload={"params": {"to": aid, "subject": "hi",
                                            "body": "hello-agent"}},
                        _="tester", **kw)
            assert sent["success"] is True
            inbox = result_of(dispatch(services, aid, {
                "command": "execute", "app_id": "agent_mail",
                "action": {"op": "inbox"},
            }), "execute")
            subjects = [m.get("subject") for m in inbox.get("messages", [])]
            assert "hi" in subjects
        finally:
            stop_services(services)


def test_forbidden_tool_and_op_rejected() -> None:
    """Agent-only tools and destructive ops are refused with 403."""
    from api_service.routers import apps_router

    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            kw = {
                "agent_mgr": services["agent_mgr"],
                "agent_app_mgr": services["agent_app_mgr"],
                "app_tab_mgr": services["app_tab_mgr"],
                "past_actions_svc": services["past_actions_svc"],
                "time_svc": services["time_svc"],
            }
            with pytest.raises(HTTPException) as exc:
                _run(apps_router.run_human_action, agent_id=aid,
                     app_id="terminal", action="run",
                     payload={}, _="tester", **kw)
            assert exc.value.status_code == 403
            install_app(services, aid, "agent_mail")
            with pytest.raises(HTTPException) as exc2:
                _run(apps_router.run_human_action, agent_id=aid,
                     app_id="agent_mail", action="clear",
                     payload={}, _="tester", **kw)
            assert exc2.value.status_code == 403
        finally:
            stop_services(services)
