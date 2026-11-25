"""Smoke: two residual note/diary command-parity edges.

* An empty ``note_id`` still reaches the in-turn error channel on both paths.
  An older xfail claimed the runner swallowed it; it now surfaces the same
  bounded payload as ``_dispatch``.
* ``list_diary`` with more rows than the shared cap reports ``truncated`` and
  the exact total on both paths, so an omitted entry is observable to a human
  instead of silently disappearing. No sibling creates enough rows to cross
  that boundary.

Observations are the bounded payloads and stored rows we set, never the wording
of a rendered interface.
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

NOTE_COMMANDS = ["edit_note", "reset_note_lifetime", "delete_note"]
DIARY_ROWS = 25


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


def _drive(services: dict, aid: str, path: str, payload: dict):
    if path == "sim":
        return dispatch(services, aid, payload)
    agent = services["agent_mgr"].get_agent(aid)
    return _runner(services)._handle_commands_in_order(json.dumps(payload), agent, aid)


def _error_payloads(path: str, raw) -> list[dict]:
    """Normalize the two in-turn result channels down to ``data`` payloads.

    The simulator labels an error with ``type``; the runner uses ``command``.
    Only the bounded ``data`` payload is compared, never the channel label.
    """
    results = raw if path == "sim" else raw[2]
    return [r["data"] for r in results
            if isinstance(r, dict) and (r.get("command") or r.get("type")) == "error"]


def _note_rows(services: dict, aid: str) -> list[tuple]:
    return [(n["title"], n["content"], n["max_interactions"])
            for n in services["notes_manager"].list_notes(aid)]


@pytest.mark.parametrize("command", NOTE_COMMANDS)
def test_empty_note_id_same_in_turn_error(command: str) -> None:
    """An empty id is refused identically and leaves no note state behind."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"empty-id-{command}-{path}").agent_id
                payload = {"command": command, "note_id": "", "content": "new body"}
                if command != "edit_note":
                    payload["max_interactions"] = 3
                errors = _error_payloads(path, _drive(services, aid, path, payload))
                assert len(errors) == 1 and isinstance(errors[0], dict)
                assert set(errors[0]) == {"error"}
                observed[path] = (errors, _note_rows(services, aid))
            assert observed["sim"] == observed["run"]
            assert observed["run"][1] == []
        finally:
            stop_services(services)


def test_list_diary_over_cap_same_bounded_payload() -> None:
    """More rows than the cap yields the same total, newest-first slice and flag."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"diary-cap-{path}").agent_id
                for i in range(DIARY_ROWS):
                    services["svc"].execute(
                        "INSERT INTO agent_diary "
                        "(agent_id, date, content, created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (aid, f"2020-01-{i + 1:02d}", f"body-{i}",
                         "2020-01-01", "2020-01-01"),
                    )
                results = _drive(services, aid, path, {"command": "list_diary"})
                results = results if path == "sim" else results[2]
                payloads = [r["data"] for r in results
                            if isinstance(r, dict) and r.get("command") == "list_diary"]
                assert len(payloads) == 1
                payload = payloads[0]
                observed[path] = (
                    payload["total_count"],
                    len(payload["entries"]),
                    payload["truncated"],
                    [e["date"] for e in payload["entries"]],
                )
            assert observed["sim"] == observed["run"]
            assert observed["run"][0] == DIARY_ROWS
            assert observed["run"][1] < DIARY_ROWS
            assert observed["run"][2] is True
            assert observed["run"][3] == sorted(observed["run"][3], reverse=True)
        finally:
            stop_services(services)
