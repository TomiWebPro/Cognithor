from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request

from endpoint import EndpointManager

from ..auth import get_current_user, require_admin, require_agent_owner
from ..dependencies import get_config_mgr, get_endpoint_mgr

router = APIRouter(tags=["stats"])

DEFAULT_PERIODS = ["1h", "3h", "12h", "24h", "7d", "all"]

# Issue #304: bound the synchronous aggregate work per request.
_MAX_PERIODS_CHARS = 256
_MAX_PERIODS_COUNT = 10
_ALLOWED_PERIODS = frozenset({"1h", "3h", "12h", "24h", "7d", "all"})


def _parse_periods(periods: str) -> list[str]:
    """Cap, dedupe and allowlist the periods query param (issue #304)."""
    if not periods:
        return list(DEFAULT_PERIODS)
    if len(periods) > _MAX_PERIODS_CHARS:
        raise HTTPException(status_code=422, detail="periods query too long")
    seen: list[str] = []
    for part in periods.split(","):
        token = part.strip()
        if not token:
            continue
        if token not in _ALLOWED_PERIODS:
            raise HTTPException(status_code=422, detail=f"Unknown period: {token!r}")
        if token not in seen:
            seen.append(token)
    if len(seen) > _MAX_PERIODS_COUNT:
        raise HTTPException(status_code=422, detail="Too many periods")
    return seen or list(DEFAULT_PERIODS)


async def _require_stats_scope(
    request: Request,
    current_user: str = Depends(get_current_user),
    config_mgr=Depends(get_config_mgr),
):
    if config_mgr.is_admin(current_user):
        return
    agent_id = request.query_params.get("agent_id")
    if not agent_id:
        raise HTTPException(status_code=403, detail="Administrator privileges required for global statistics")
    agent_mgr = getattr(request.app.state, "agent_mgr", None)
    if agent_mgr is None:
        raise HTTPException(status_code=503, detail="Agent ownership unavailable")
    require_agent_owner(agent_mgr, agent_id, current_user, config_mgr)


@router.get("/stats/tokens", dependencies=[Depends(_require_stats_scope)])
async def get_token_usage(
    request: Request = None,
    periods: str = "",
    agent_id: Optional[str] = None,
    endpoint_mgr: EndpointManager = Depends(get_endpoint_mgr),
    _: str = Depends(get_current_user),
):
    period_list = _parse_periods(periods)
    data = endpoint_mgr.tracker.get_token_usage_by_period(period_list, agent_id=agent_id)
    return {"periods": data}


@router.get("/stats/tokens/by-agent", dependencies=[Depends(require_admin)])
async def get_token_usage_by_agent(
    request: Request = None,
    periods: str = "",
    endpoint_mgr: EndpointManager = Depends(get_endpoint_mgr),
    _: str = Depends(get_current_user),
):
    period_list = _parse_periods(periods)
    agents = endpoint_mgr.tracker.get_token_usage_by_agent_periods(period_list)
    return {"agents": agents}


@router.get("/stats/timing", dependencies=[Depends(_require_stats_scope)])
async def get_timing(
    request: Request = None,
    periods: str = "",
    agent_id: Optional[str] = None,
    endpoint_mgr: EndpointManager = Depends(get_endpoint_mgr),
    _: str = Depends(get_current_user),
):
    period_list = _parse_periods(periods)
    timing = endpoint_mgr.tracker.get_timing_by_period(period_list, agent_id=agent_id)
    first_hours = endpoint_mgr.tracker._period_to_hours(period_list[0]) if period_list else None
    idle = endpoint_mgr.tracker.get_idle_breakdown(
        period_hours=first_hours,
        agent_id=agent_id,
    )
    return {"periods": timing, "idle": idle}


@router.get("/stats/timing/by-agent", dependencies=[Depends(require_admin)])
async def get_timing_by_agent(
    request: Request = None,
    periods: str = "",
    endpoint_mgr: EndpointManager = Depends(get_endpoint_mgr),
    _: str = Depends(get_current_user),
):
    period_list = _parse_periods(periods)
    data = endpoint_mgr.tracker.get_timing_by_agent_periods(period_list)
    return {"agents": data}


@router.get("/stats/past-action-errors", dependencies=[Depends(_require_stats_scope)])
async def get_past_action_errors(
    request: Request = None,
    agent_id: Optional[str] = None,
    category: Optional[str] = None,
    app_id: Optional[str] = None,
    limit: int = 100,
    offset: int = 0,
    _: str = Depends(get_current_user),
):
    past_actions_svc = getattr(request.app.state, "past_actions_svc", None) if request else None
    if past_actions_svc is None:
        raise HTTPException(status_code=503, detail="Past actions service unavailable")
    errors = past_actions_svc.get_error_logs(
        agent_id=agent_id,
        category=category,
        app_id=app_id,
        limit=limit,
        offset=offset,
    )
    summary = past_actions_svc.get_error_summary(agent_id=agent_id)
    return {"errors": errors, "summary": summary}
