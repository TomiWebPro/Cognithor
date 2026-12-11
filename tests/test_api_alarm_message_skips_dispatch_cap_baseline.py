"""Regression tests for the alarm creation route's message and time type (#310)."""

from __future__ import annotations

import asyncio
import inspect

import pytest

from api_service.auth import get_current_user
from api_service.routers.alarms_router import create_alarm
from fastapi.params import Depends as DependsParam

AGENT_ID = "agent-310"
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


def test_control_create_alarm_still_requires_a_jwt() -> None:
    """Control (#310): the JWT dependency gate is intact on the write route."""
    params = inspect.signature(create_alarm).parameters
    assert isinstance(params["_"].default, DependsParam)
    assert params["_"].default.dependency is get_current_user


@pytest.mark.parametrize(
    "message", ["A" * 499, "A" * 500, "界" * 501, "A" * 5000],
    ids=["below-limit", "at-limit", "unicode-over-limit", "long"],
)
def test_message_is_bounded_in_service_call_and_response(message: str) -> None:
    result, stored = _drive({"time": FUTURE_TIME, "message": message})
    assert stored["message"] == result["message"] == message[:500]


def test_non_string_message_is_coerced_and_clamped() -> None:
    """FIXED (#310): a list message is coerced to str and clamped at 500."""
    payload_message = ["first", "second"]
    result, stored = _drive({"time": FUTURE_TIME, "message": payload_message})

    assert isinstance(stored["message"], str)
    assert len(stored["message"]) <= 500
    assert result["message"] == stored["message"]


def test_time_type_is_normalized() -> None:
    """FIXED (#310): an arbitrary time_type falls back to agent."""
    _result, stored = _drive(
        {"time": FUTURE_TIME, "message": "tick", "time_type": "bogus-type"}
    )
    assert stored["time_type"] == "agent"
