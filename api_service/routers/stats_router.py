from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request

from endpoint import EndpointManager

from ..auth import get_current_user
from ..dependencies import get_endpoint_mgr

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


@router.get("/stats/tokens")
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


@router.get("/stats/tokens/by-agent")
async def get_token_usage_by_agent(
    request: Request = None,
    periods: str = "",
    endpoint_mgr: EndpointManager = Depends(get_endpoint_mgr),
    _: str = Depends(get_current_user),
):
    period_list = _parse_periods(periods)
    agents = endpoint_mgr.tracker.get_token_usage_by_agent_periods(period_list)
    return {"agents": agents}


@router.get("/stats/timing")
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


@router.get("/stats/timing/by-agent")
async def get_timing_by_agent(
    request: Request = None,
    periods: str = "",
    endpoint_mgr: EndpointManager = Depends(get_endpoint_mgr),
    _: str = Depends(get_current_user),
):
    period_list = _parse_periods(periods)
    data = endpoint_mgr.tracker.get_timing_by_agent_periods(period_list)
    return {"agents": data}
