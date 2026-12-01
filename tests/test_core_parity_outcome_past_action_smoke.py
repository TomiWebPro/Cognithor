"""Unmarked parity guards for command outcomes persisted in ``__past_actions__``.

agent.md (Testing rules) makes the simulator the contract: driving the same
command through ``_dispatch`` and through ``AgentRunner._handle_commands_in_order``
must leave the same observable state. Older files pinned these outcome shapes
only under stale ``xfail(strict=True)`` guards (which do not fail a suite when
they XPASS), so the fixes are not actually protected. This file closes the
gaps for: a clamped ``set_alarm`` message, the exact missing-time error
payload, note commands (which must record *no* assistant action), and diary
provenance.

Observations are stored row fields (role, app_id, decoded JSON keys/values)
and stored alarm rows — never rendered wording.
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


def _drive(services: dict, agent_id: str, path: str, payload: dict) -> None:
    raw = json.dumps(payload)
    if path == "sim":
        dispatch(services, agent_id, raw)
    else:
        agent = services["agent_mgr"].get_agent(agent_id)
        _runner(services)._handle_commands_in_order(raw, agent, agent_id)


def _assistant_rows(services: dict, agent_id: str) -> list:
    return [r for r in services["past_actions_svc"].get_recent_actions(agent_id, 50)
            if r.role == "assistant"]


def _decoded(rows: list) -> list[dict]:
    out = []
    for row in rows:
        try:
            payload = json.loads(row.content)
        except (ValueError, TypeError):
            continue
        if isinstance(payload, dict):
            out.append(payload)
    return out


def test_alarm_message_clamp_visible_and_equal_both_paths() -> None:
    """A 700-char message is clamped to 500 in the alarm row and the outcome."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"clamp-{path}").agent_id
                _drive(services, aid, path, {
                    "command": "set_alarm", "time": FUTURE, "message": "x" * 700,
                })
                outcomes = [p for p in _decoded(_assistant_rows(services, aid))
                            if p.get("success") is True]
                assert len(outcomes) == 1
                outcome_msg = outcomes[0]["message"]
                stored = [a["message"] for a in services["alarm_svc"].list_alarms(aid)]
                assert stored == [outcome_msg]
                assert len(outcome_msg) == 500
                assert outcome_msg == "x" * 500
                observed[path] = (outcome_msg, stored)
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)


def test_missing_time_error_payload_shape_both_paths() -> None:
    """A missing-time set_alarm records exactly one key-only error, no alarm."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"mt-shape-{path}").agent_id
                _drive(services, aid, path, {
                    "command": "set_alarm", "time": "", "time_type": "agent",
                    "message": "y" * 700,
                })
                payloads = _decoded(_assistant_rows(services, aid))
                assert len(payloads) == 1
                payload = payloads[0]
                assert set(payload) == {"error"}
                assert "time" in payload["error"] and "set_alarm" in payload["error"]
                assert services["alarm_svc"].list_alarms(aid) == []
                observed[path] = set(payload)
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)


def test_note_commands_record_no_assistant_action_both_paths() -> None:
    """FIXED (#493): note mutations leave one compact cause row on each path."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"note-pa-{path}").agent_id
                _drive(services, aid, path, {
                    "command": "create_note", "title": "T", "content": "body",
                })
                notes = services["notes_manager"].list_notes(aid)
                assert len(notes) == 1
                nid = notes[0]["id"]
                for payload in (
                    {"command": "edit_note", "note_id": nid, "content": "updated"},
                    {"command": "reset_note_lifetime", "note_id": nid,
                     "max_interactions": 7},
                    {"command": "delete_note", "note_id": nid},
                ):
                    _drive(services, aid, path, payload)
                rows = _assistant_rows(services, aid)
                # Random note ids differ per agent; compare shapes only.
                normalized = []
                for r in rows:
                    try:
                        payload = json.loads(r.content)
                    except (ValueError, TypeError):
                        payload = {}
                    if isinstance(payload, dict):
                        payload = {k: v for k, v in payload.items()
                                   if k != "note_id"}
                    normalized.append((r.app_id, json.dumps(payload, sort_keys=True)))
                observed[path] = sorted(normalized)
            assert len(observed["sim"]) == 4
            assert observed["sim"] == observed["run"]
            assert all(app == "__notes__" for app, _ in observed["run"])
        finally:
            stop_services(services)


def test_diary_commands_record_diary_provenance_both_paths() -> None:
    """write_diary and list_diary tag their assistant past action __diary__."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(name=f"diary-pa-{path}").agent_id
                _drive(services, aid, path, {"command": "write_diary", "content": "note"})
                _drive(services, aid, path, {"command": "list_diary"})
                observed[path] = [r.app_id for r in _assistant_rows(services, aid)]
                assert observed[path] == ["__diary__", "__diary__"]
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)
