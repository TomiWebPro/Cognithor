"""The __note__ tab's recovery command exists on both paths (#457).

Issue #457: a truncated ``__note__`` tab promised "full content via
list_notes", but no dispatch path implemented it. ``list_notes`` is now a
brace command next to ``list_diary``, backed by one bounded helper, with the
same past-action provenance on both paths.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

from app_check import dispatch, make_services, result_of, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler


def _read(results, command):
    for r in results:
        data = r.get("data") or {}
        if r.get("command") == command and isinstance(data, dict):
            return data
    raise AssertionError(f"no {command} result in {results!r}")


def _runner(services) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"], endpoint_mgr=None,
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def test_list_notes_returns_full_content_on_both_paths() -> None:
    """A truncated note's full body is reachable via list_notes in sim and run."""
    import json as _json

    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        with tempfile.TemporaryDirectory() as tmp:
            services, _ = make_services(Path(tmp))
            try:
                services["alarm_scheduler"].stop()
                body = "line\n" * 50 + "TAIL-MARKER"
                for path in ("sim", "run"):
                    aid = services["agent_mgr"].create_agent(
                        name=f"ln-{path}").agent_id
                    services["notes_manager"].create_note(
                        aid, "Big", body, 100)
                    if path == "sim":
                        results = dispatch(services, aid, {"command": "list_notes"})
                        data = _read(results, "list_notes")
                    else:
                        agent = services["agent_mgr"].get_agent(aid)
                        _resp, _w, visible, _o = _runner(services)._handle_commands_in_order(
                            _json.dumps({"command": "list_notes"}), agent, aid)
                        data = _read(visible, "list_notes")
                    assert data["total_count"] == 1
                    assert data["truncated"] is False
                    assert data["notes"][0]["content"].endswith("TAIL-MARKER")
                    rows = [r for r in services["past_actions_svc"]
                            .get_recent_actions(aid, 5) if r.app_id == "__notes__"]
                    assert len(rows) == 1
            finally:
                stop_services(services)
    finally:
        root.handlers = saved
