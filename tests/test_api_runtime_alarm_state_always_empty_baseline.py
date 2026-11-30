"""Runtime-inspection endpoints always report zero alarms (#314).

``api_service/routers/agents_router.py`` looks the alarm service up under
``getattr(request.app.state, "alarm_service", None)`` in both
``list_agents_runtime`` (:39) and ``_build_runtime`` (:156). The service is
actually registered as ``app.state.alarm_svc`` (``api_service/main.py:87``),
the same attribute the dedicated alarms endpoint uses, so both lookups fall
through to ``None`` and every runtime view reports ``"alarms": []`` /
``"alarms_count": 0`` while real alarms exist. This is a silent false negative
on the human observability surface (agent.md rule 1 / VISION.md:22-23).

Observation smokes: structural only (an alarm service registered under the
correct attribute is ignored and the runtime view returns zero alarms), never
interface wording. Pinned as a KNOWN BASELINE so changing either lookup to
``alarm_svc`` flips these assertions; a control proves the fake service really
does hold two alarms when queried under the attribute name the code uses today.
"""

from __future__ import annotations

import asyncio
import types

from api_service.routers import agents_router

ALARMS = [{"id": "a1"}, {"id": "a2"}]


class _AlarmSvc:
    """Stand-in for the alarm service registered at ``app.state.alarm_svc``."""

    def list_alarms(self, agent_id):
        return list(ALARMS)

    def batch_list_alarms(self, agent_ids):
        return {aid: list(ALARMS) for aid in agent_ids}


class _Config:
    """The operator identity sees every agent (issue #214 scoping)."""

    def is_admin(self, username):
        return True


def _request_with_alarm_svc():
    """A request whose state has the REAL attribute name (alarm_svc) only."""
    state = types.SimpleNamespace(alarm_svc=_AlarmSvc(), config_mgr=_Config())
    return types.SimpleNamespace(app=types.SimpleNamespace(state=state))


def _request_with_legacy_attr():
    """A request using the name the buggy lookups currently read."""
    state = types.SimpleNamespace(alarm_service=_AlarmSvc(), config_mgr=_Config())
    return types.SimpleNamespace(app=types.SimpleNamespace(state=state))


_AGENT = types.SimpleNamespace(agent_id="ag1", context_window=4096, name="n")


class _AgentMgr:
    def list_agents(self):
        return [_AGENT]


def test_single_agent_runtime_ignores_the_registered_alarm_svc() -> None:
    """KNOWN BASELINE (#314): /agents/{id}/runtime reports zero real alarms."""
    out = agents_router._build_runtime(_AGENT, _AgentMgr(), _request_with_alarm_svc())
    assert out["alarms"] == []
    assert out["alarms_count"] == 0


def test_list_agents_runtime_ignores_the_registered_alarm_svc() -> None:
    """KNOWN BASELINE (#314): /agents/runtime reports zero real alarms too."""
    out = asyncio.run(
        agents_router.list_agents_runtime(
            _AgentMgr(),
            _request_with_alarm_svc(),
            config_mgr=_Config(),
            current_user="tester",
        )
    )
    assert len(out) == 1
    assert out[0]["alarms"] == []
    assert out[0]["alarms_count"] == 0


def test_control_service_really_holds_two_alarms() -> None:
    """Control (#314): with the attribute name read today, alarms are visible.

    This proves the empty results above come from the wrong attribute name,
    not from an alarm service that has no alarms.
    """
    out = agents_router._build_runtime(_AGENT, _AgentMgr(), _request_with_legacy_attr())
    assert out["alarms_count"] == 2
    assert out["alarms"] == ALARMS
