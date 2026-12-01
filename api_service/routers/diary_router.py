from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from agents_service import AgentManager
from core import DiaryService, TimeService

from ..auth import get_current_user, require_agent_scope
from ..world_audit import past_actions_svc_dep, record_world_mutation

router = APIRouter(tags=["diary"], dependencies=[Depends(require_agent_scope)])


def _get_diary_svc(request: Request) -> DiaryService:
    return request.app.state.diary_svc


def _get_agent_mgr(request: Request) -> AgentManager:
    return request.app.state.agent_mgr


def _get_time_svc(request: Request) -> TimeService:
    return request.app.state.time_svc


@router.post("/agents/{agent_id}/diary")
async def append_diary(
    agent_id: str,
    payload: dict,
    diary_svc: DiaryService = Depends(_get_diary_svc),
    agent_mgr: AgentManager = Depends(_get_agent_mgr),
    time_svc: TimeService = Depends(_get_time_svc),
    past_actions_svc=Depends(past_actions_svc_dep),
    _: str = Depends(get_current_user),
):
    agent = agent_mgr.get_agent(agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    content = payload.get("content", "")
    if not content:
        raise HTTPException(status_code=422, detail="Field 'content' is required")
    # Issue #319: file under the agent's simulated clock like both dispatch
    # paths do — the previous wall-clock default filed REST entries under a
    # different date the simulator could never show.
    result = diary_svc.append_diary(agent_id, content, time_svc=time_svc)
    # Issue #320: the dispatch paths record this write; the REST path now
    # leaves the same compact cause row instead of a silent world change.
    record_world_mutation(past_actions_svc, agent_id, app_id="__diary__",
                          action="appended",
                          summary=result.get("past_action_summary") or "Diary appended via API",
                          extra={"type": "diary", "date": result.get("date")},
                          time_svc=time_svc)
    return result


@router.get("/agents/{agent_id}/diary")
async def list_diary(
    agent_id: str,
    date: str = Query(None, description="Optional date filter (YYYY-MM-DD)"),
    diary_svc: DiaryService = Depends(_get_diary_svc),
    agent_mgr: AgentManager = Depends(_get_agent_mgr),
    _: str = Depends(get_current_user),
):
    agent = agent_mgr.get_agent(agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    entries = diary_svc.list_entries(agent_id, date=date)
    return {
        "agent_id": agent_id,
        "entries": [
            {
                "date": e.date,
                "content": e.content,
                "created_at": e.created_at,
                "updated_at": e.updated_at,
            }
            for e in entries
        ],
    }
