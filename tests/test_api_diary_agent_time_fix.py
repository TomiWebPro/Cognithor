"""REST diary writes use the agent's simulated clock (#319).

Issue #319: ``POST /agents/{id}/diary`` filed entries under wall-clock UTC
while both dispatch paths file under the agent's simulated clock — the same
text landed on different dates and the REST entry never appeared in the
simulator's "Today" view. The route now passes ``app.state.time_svc`` through.
"""

from __future__ import annotations

import inspect

from api_service.routers import diary_router


def test_append_diary_passes_time_svc() -> None:
    """The POST route files under agent time, like runner and simulator."""
    src = inspect.getsource(diary_router.append_diary)
    assert "time_svc=time_svc" in src
    assert "TimeService = Depends(_get_time_svc)" in src
    assert "request.app.state.time_svc" in inspect.getsource(
        diary_router._get_time_svc)
