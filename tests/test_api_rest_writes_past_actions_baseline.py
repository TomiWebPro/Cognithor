"""REST writes into notes/diary/alarms leave no trace in __past_actions__ (#320).

The three JWT-authenticated routers mutate state directly — ``notes_router.py``
``create_note``/``update_note``/``delete_note``/``extend_note``,
``diary_router.py`` ``append_diary`` (``:35``) and ``alarms_router.py``
``create_alarm`` (``:51``) — but ``grep -rn record_action api_service/`` returns
zero writes. The two agent-facing dispatch paths do record a compact assistant
action for the same operations (``core/agent/runner.py:487-500``,
``sim_agent_service/simulator.py:861-880``). So a human stepping through the
simulator sees a note appear in ``__notes__``, a line in ``__diary__`` or an
``[Alarm Ringing!]`` banner with no cause line in ``__past_actions__``: the world
changed but why is unobservable.

Observation smokes: drive the real REST route coroutines against the temp
service stack and READ both the resulting state and the ``__past_actions__``
tier; then probe ``api_service/`` for the absent ``record_action``. Pinned as a
KNOWN BASELINE so funnelling REST writes through the shared past-action writer
flips these into one bounded cause line per mutation. No timestamps, tab ids or
wording snapshots beyond the presence/absence of the audit record itself.
"""

from __future__ import annotations

import asyncio
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import ROOT, make_services, stop_services
from log_service import DbLogHandler

API_DIR = ROOT / "api_service"
RUNNER = ROOT / "core" / "agent" / "runner.py"
SIM = ROOT / "sim_agent_service" / "simulator.py"
AGENT_TIME = "2099-01-01T00:00:00+00:00"


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (shared harness artifact)."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


class _AgentMgrProxy:
    """Only the route's existence check is needed; delegate to the real mgr."""

    def __init__(self, real):
        self._real = real

    def get_agent(self, agent_id):
        return self._real.get_agent(agent_id)


def _run(route, **kwargs):
    return asyncio.run(route(**kwargs))


def test_rest_diary_write_has_no_cause_line_known_baseline():
    """FIXED (#320): a REST diary write leaves one compact cause row."""
    from api_service.routers.diary_router import append_diary

    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            result = _run(
                append_diary,
                agent_id=aid,
                payload={"content": "via-rest"},
                diary_svc=services["diary_svc"],
                agent_mgr=_AgentMgrProxy(services["agent_mgr"]),
                time_svc=services["time_svc"],
                past_actions_svc=services["past_actions_svc"],
                _="tester",
            )
            assert result["success"] is True
            assert result["type"] == "diary"
            # The diary state is genuinely mutated ...
            entries = services["diary_svc"].list_entries(aid)
            assert any(e.content == "via-rest" for e in entries)
            # ... and the audit tier carries exactly one bounded cause line.
            past = services["past_actions_svc"]
            assert past.count_actions(aid) == 1
            rows = past.get_recent_actions(aid, 5)
            assert rows[0].app_id == "__diary__"
            assert past.generate_tab_interface(aid) is not None
        finally:
            stop_services(services)


def test_rest_note_and_alarm_writes_leave_no_audit_trail_known_baseline():
    """FIXED (#320): REST note + alarm writes each leave one cause row."""
    from api_service.routers.alarms_router import create_alarm
    from api_service.routers.notes_router import create_note

    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            proxy = _AgentMgrProxy(services["agent_mgr"])
            note = _run(
                create_note,
                agent_id=aid,
                payload={"title": "t", "content": "via-rest"},
                notes_manager=services["notes_manager"],
                agent_mgr=proxy,
                past_actions_svc=services["past_actions_svc"],
                time_svc=services["time_svc"],
                _="tester",
            )
            assert note["content"] == "via-rest"
            assert any(
                n["content"] == "via-rest"
                for n in services["notes_manager"].list_notes(aid)
            )

            alarm = _run(
                create_alarm,
                agent_id=aid,
                payload={"time": AGENT_TIME, "time_type": "agent", "message": "m"},
                alarm_svc=services["alarm_svc"],
                agent_mgr=proxy,
                past_actions_svc=services["past_actions_svc"],
                time_svc=services["time_svc"],
                _="tester",
            )
            assert alarm["message"] == "m"
            assert any(
                a.get("message") == "m"
                for a in services["alarm_svc"].list_alarms(aid)
            )

            # Two successful writes, two bounded cause lines in __past_actions__.
            rows = services["past_actions_svc"].get_recent_actions(aid, 5)
            assert len(rows) == 2
            assert {r.app_id for r in rows} == {"__notes__", "__time__"}
        finally:
            stop_services(services)


def test_api_service_has_no_past_action_writer_known_baseline():
    """FIXED (#320): the routers funnel through the shared cause-line writer."""
    routers = (
        "notes_router.py",
        "diary_router.py",
        "alarms_router.py",
        "apps_router.py",
        "agents_router.py",
        "time_router.py",
    )
    for name in routers:
        src = (API_DIR / "routers" / name).read_text(encoding="utf-8")
        assert "record_world_mutation" in src or "record_global_mutation" in src
    # The write sites are present — it is only the audit step that is missing.
    assert "notes_manager.create_note(" in (
        API_DIR / "routers" / "notes_router.py"
    ).read_text(encoding="utf-8")
    assert "diary_svc.append_diary(" in (
        API_DIR / "routers" / "diary_router.py"
    ).read_text(encoding="utf-8")
    assert "alarm_svc.set_alarm(" in (
        API_DIR / "routers" / "alarms_router.py"
    ).read_text(encoding="utf-8")
    # The shared writer lives in world_audit.py; routers funnel through it,
    # with one direct record_action call site in apps_router.py.
    writers = {
        p for p in API_DIR.rglob("*.py")
        if "record_action" in p.read_text(encoding="utf-8")
    }
    assert writers == {API_DIR / "world_audit.py", API_DIR / "routers" / "apps_router.py"}, writers
    # Contrast: both agent-facing dispatch paths DO record a cause line.
    assert "record_action" in RUNNER.read_text(encoding="utf-8")
    assert "record_action" in SIM.read_text(encoding="utf-8")
