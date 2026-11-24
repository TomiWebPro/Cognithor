"""core/time alarm delivery: multi-alarm ringing and the bounded reminder.

A sibling smoke drives ``AgentRunner.run`` with a single fresh alarm. This file
closes the multi-alarm end of the same contract (runner.py:124-140):

* when several alarms fire together, every triggered alarm's id and message
  marker is delivered into the prompt the agent sees and the context it saves;
* on a later turn, with no fresh alarm but several unacknowledged triggered
  ones, the reminder stays bounded — at most three ids are discoverable and no
  full alarm message is re-prepended.

Observations are data we seeded — alarm ids and message markers we injected —
never the wording of the rendered banner.
"""

from __future__ import annotations

import datetime as dt
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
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


class _CaptureEndpoint:
    """EndpointManager stand-in: returns a fixed reply, records the prompt."""

    tracker = None

    def __init__(self) -> None:
        self.last_content = ""

    def chat(self, messages, **kwargs):
        self.last_content = messages[0].content
        return "ok", None

    def record_run(self, **kwargs) -> None:
        pass


def _runner(services: dict, endpoint: _CaptureEndpoint) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=endpoint,
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _saved_context(services: dict, agent_id: str) -> str:
    row = services["svc"].query_one(
        "SELECT last_context FROM agents WHERE agent_id = ?", (agent_id,)
    )
    return row["last_context"] or ""


def _seed_fired_alarms(services: dict, agent_id: str, count: int) -> list[tuple[str, str]]:
    """Create ``count`` alarms due on the next turn; return (id, marker) pairs."""
    services["alarm_scheduler"].stop()  # only explicit run() turns advance state
    time_svc, alarms = services["time_svc"], services["alarm_svc"]
    now = time_svc.now()
    seeded = []
    for i in range(count):
        marker = f"RING-MARKER-{i}"
        alarm_id = alarms.set_alarm(
            agent_id, (now + dt.timedelta(seconds=2)).isoformat(), message=marker
        )
        assert alarm_id
        seeded.append((alarm_id, marker))
    time_svc.set_config(agent_epoch=(now + dt.timedelta(seconds=5)).isoformat())
    return seeded


def test_all_fresh_alarms_are_delivered_and_persisted() -> None:
    """One turn with five due alarms shows every id and marker to the agent."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            seeded = _seed_fired_alarms(services, aid, 5)
            ids = [alarm_id for alarm_id, _ in seeded]
            markers = [marker for _, marker in seeded]

            endpoint = _CaptureEndpoint()
            _runner(services, endpoint).run(aid)

            assert all(alarm_id in endpoint.last_content for alarm_id in ids)
            assert all(marker in endpoint.last_content for marker in markers)
            saved = _saved_context(services, aid)
            assert all(alarm_id in saved for alarm_id in ids)
            assert all(marker in saved for marker in markers)
            assert {a["id"] for a in services["alarm_svc"].get_triggered_alarms(aid)} == set(ids)
        finally:
            stop_services(services)


def test_unacknowledged_reminder_stays_bounded_on_later_turn() -> None:
    """With five triggered alarms and no fresh one, at most three ids surface."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            seeded = _seed_fired_alarms(services, aid, 5)
            ids = [alarm_id for alarm_id, _ in seeded]
            markers = [marker for _, marker in seeded]

            # First turn consumes the fresh alarms; the second has only the
            # previous (triggered but unacknowledged) set to report.
            _runner(services, _CaptureEndpoint()).run(aid)
            second = _CaptureEndpoint()
            _runner(services, second).run(aid)

            shown = [alarm_id for alarm_id in ids if alarm_id in second.last_content]
            assert len(shown) == 3
            assert set(shown) <= set(ids)
            assert not any(marker in second.last_content for marker in markers)

            saved = _saved_context(services, aid)
            assert [alarm_id for alarm_id in ids if alarm_id in saved] == shown
        finally:
            stop_services(services)
