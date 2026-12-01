"""Runtime-inspection endpoints report the agent's real alarms (#314).

Issue #314: ``GET /agents/runtime`` and ``GET /agents/{id}/runtime`` looked up
the alarm service under ``app.state.alarm_service``, but the app registers it
as ``alarm_svc`` — so both endpoints always rendered ``alarms: []`` /
``alarms_count: 0`` while ``GET /agents/{id}/alarms`` listed the real alarms.
"""

from __future__ import annotations

import inspect

from api_service.routers import agents_router


def test_runtime_endpoints_use_registered_alarm_svc_attribute() -> None:
    """Both runtime builders read the attribute main.py actually registers."""
    for name in ("list_agents_runtime", "_build_runtime"):
        src = inspect.getsource(getattr(agents_router, name))
        assert 'getattr(request.app.state, "alarm_svc", None)' in src, name
        assert '"alarm_service"' not in src, name
