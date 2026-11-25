"""Runner <-> simulator parity: set_alarm clamp x missing/rejected time.

Sibling smokes pin the clamp on a *valid* time and the missing-time assistant
outcome separately. This one drives the two edges together: a rejected alarm
(missing, empty or past time) must never persist the supplied ``message``, and
the structured assistant outcome it records must have the same shape through
``_dispatch`` and ``AgentRunner._handle_commands_in_order``. A valid-time alarm
with a boundary-length message is the control that still stores the clamp.

Observations are state we set — stored alarm rows and outcome *shapes* (error
vs success + clamped message length), never the wording of a rendered message.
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
PAST = "2001-01-01T00:00:00+00:00"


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


def _drive(services: dict, aid: str, path: str, payload: dict) -> None:
    if path == "sim":
        dispatch(services, aid, payload)
    else:
        agent = services["agent_mgr"].get_agent(aid)
        _runner(services)._handle_commands_in_order(json.dumps(payload), agent, aid)


def _stored_alarms(services: dict, aid: str) -> list:
    """Stored (message, time_type) pairs — the state the clamp/rejection owns."""
    return [(a["message"], a["time_type"])
            for a in services["alarm_svc"].list_alarms(aid)]


def _assistant_shapes(services: dict, aid: str) -> list:
    """Structure of each assistant outcome: error, or success + message length.

    A random alarm id and the wording of an error are deliberately discarded;
    only the shape both paths must agree on is observed.
    """
    shapes = []
    for row in services["past_actions_svc"].get_recent_actions(aid, 50):
        if row.role != "assistant":
            continue
        try:
            payload = json.loads(row.content)
        except (TypeError, ValueError):
            shapes.append("other")
            continue
        if not isinstance(payload, dict):
            shapes.append("other")
        elif "error" in payload:
            shapes.append("error")
        elif payload.get("success") is True:
            shapes.append("success:" + str(len(payload.get("message", ""))))
        else:
            shapes.append("keys:" + ",".join(sorted(payload)))
    return shapes


@pytest.mark.parametrize("payload", [
    {"command": "set_alarm", "message": "x" * 600},          # missing time
    {"command": "set_alarm", "time": "", "message": "y" * 600},  # empty time
    {"command": "set_alarm", "time": PAST, "message": "z" * 600},  # past time
])
def test_rejected_alarm_stores_nothing_and_records_same_shape(payload: dict) -> None:
    """A rejected alarm never persists its message and both outcomes agree."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"clamp-reject-{path}").agent_id
                _drive(services, aid, path, payload)
                observed[path] = (_stored_alarms(services, aid),
                                  _assistant_shapes(services, aid))
            assert observed["sim"] == observed["run"]
            for stored, shapes in observed.values():
                assert stored == []          # no alarm row from a rejected time
                assert shapes == ["error"]   # one structured error, no message echo
        finally:
            stop_services(services)


@pytest.mark.parametrize("message", ["m" * 499, "m" * 500, "m" * 501, "界" * 501])
def test_valid_alarm_stores_same_clamped_message_and_shape(message: str) -> None:
    """Control: a valid-time alarm clamps identically on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"clamp-ok-{path}").agent_id
                _drive(services, aid, path, {
                    "command": "set_alarm", "time": FUTURE, "message": message,
                })
                observed[path] = (_stored_alarms(services, aid),
                                  _assistant_shapes(services, aid))
            assert observed["sim"] == observed["run"]
            stored, shapes = observed["run"]
            assert stored == [(message[:500], "agent")]
            assert shapes == ["success:" + str(len(message[:500]))]
        finally:
            stop_services(services)
