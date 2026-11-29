"""REST ``POST /agents/{id}/alarms`` forwards an unbounded alarm message (#310).

Both agent-facing dispatch paths bound the ``set_alarm`` message at 500 chars:
``AgentRunner._handle_commands_in_order`` clamps with ``[:500]``
(``core/agent/runner.py:631``) and simulator ``_dispatch`` clamps with
``MAX_ALARM_MESSAGE_CHARS = 500`` plus the shared ``_normalize_alarm_message``
(``sim_agent_service/simulator.py:55,941-942``). The REST write path does
neither: ``api_service/routers/alarms_router.py:49-51`` takes
``payload.get("message", "")`` and ``payload.get("time_type", "agent")`` raw
and hands both straight to ``AlarmService.set_alarm``, which persists the
string verbatim (``core/time/alarm_service.py:91-124``). Any JWT holder can
therefore create a multi-megabyte message (or a list/dict bound as a Python
repr) that neither dispatch path could ever produce; the ringing banner then
prepends it to every rebuilt turn.

Observation smokes, no DB or network: drive the real ``create_alarm`` route
function with a recording alarm service and stub manager, and READ the stored
and returned message. Structural checks contrast the two clamped dispatch
paths with the unclamped route. Pinned as a KNOWN BASELINE so a shared
authoritative clamp flips these assertions. No api_service/core edits.
"""

from __future__ import annotations

import asyncio
import inspect

from api_service.auth import get_current_user
from api_service.routers.alarms_router import create_alarm
from core.agent.runner import AgentRunner
from fastapi.params import Depends as DependsParam
from sim_agent_service.simulator import MAX_ALARM_MESSAGE_CHARS, _dispatch

AGENT_ID = "agent-310"
LONG_MESSAGE = "A" * 5000
FUTURE_TIME = "2099-01-01T00:00:00"


class _StubAgentManager:
    """Non-None agent so the route proceeds past the 404 guard."""

    def get_agent(self, agent_id: str):
        return {"agent_id": agent_id}


class _RecordingAlarmService:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    def set_alarm(
        self,
        agent_id: str,
        alarm_time: str,
        time_type: str = "agent",
        message: str = "",
    ) -> str:
        self.calls.append(
            {
                "agent_id": agent_id,
                "alarm_time": alarm_time,
                "time_type": time_type,
                "message": message,
            }
        )
        return "alarm-310"


def _drive(payload: dict) -> tuple[dict, dict]:
    svc = _RecordingAlarmService()
    result = asyncio.run(
        create_alarm(
            AGENT_ID,
            payload,
            alarm_svc=svc,
            agent_mgr=_StubAgentManager(),
            _="attacker-jwt",
        )
    )
    return result, svc.calls[0]


def test_control_both_dispatch_paths_bound_the_message_at_500() -> None:
    """Control (#310): runner and simulator clamp; the route must match them."""
    assert MAX_ALARM_MESSAGE_CHARS == 500
    assert "[:500]" in inspect.getsource(AgentRunner._handle_commands_in_order)
    sim_src = inspect.getsource(_dispatch)
    assert "MAX_ALARM_MESSAGE_CHARS" in sim_src
    assert "[:MAX_ALARM_MESSAGE_CHARS]" in sim_src


def test_control_create_alarm_still_requires_a_jwt() -> None:
    """Control (#310): the JWT dependency gate is intact on the write route."""
    params = inspect.signature(create_alarm).parameters
    assert isinstance(params["_"].default, DependsParam)
    assert params["_"].default.dependency is get_current_user


def test_long_message_is_persisted_verbatim_known_baseline() -> None:
    """KNOWN BASELINE (#310): the REST path stores all 5000 chars, not 500."""
    result, stored = _drive({"time": FUTURE_TIME, "message": LONG_MESSAGE})

    assert len(stored["message"]) == 5000  # dispatch paths would store 500
    assert stored["message"] == LONG_MESSAGE
    assert result["message"] == LONG_MESSAGE


def test_non_string_message_is_forwarded_raw_known_baseline() -> None:
    """KNOWN BASELINE (#310): a list message reaches set_alarm uncoerced."""
    payload_message = ["first", "second"]
    _result, stored = _drive({"time": FUTURE_TIME, "message": payload_message})

    assert stored["message"] == payload_message  # no str(...) coercion
    assert isinstance(stored["message"], list)


def test_time_type_is_not_normalized_known_baseline() -> None:
    """KNOWN BASELINE (#310): an arbitrary time_type is forwarded untouched."""
    _result, stored = _drive(
        {"time": FUTURE_TIME, "message": "tick", "time_type": "bogus-type"}
    )
    assert stored["time_type"] == "bogus-type"  # neither "agent" nor "real"


def test_route_source_has_no_clamp_or_normalizer_known_baseline() -> None:
    """KNOWN BASELINE (#310): no caller-side bound exists at this call site."""
    src = inspect.getsource(create_alarm)
    assert 'payload.get("message", "")' in src
    assert "alarm_svc.set_alarm(" in src
    assert "[:500]" not in src
    assert "str(message" not in src
    assert "normalize_time_type" not in src
    assert "time_svc" not in src
