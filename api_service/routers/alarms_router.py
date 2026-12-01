from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from agents_service import AgentManager
from core import AlarmService

from ..auth import get_current_user, require_agent_scope
from ..world_audit import past_actions_svc_dep, record_world_mutation, time_svc_dep

router = APIRouter(tags=["alarms"], dependencies=[Depends(require_agent_scope)])


def _get_alarm_svc(request: Request) -> AlarmService:
    return request.app.state.alarm_svc


def _get_agent_mgr(request: Request) -> AgentManager:
    return request.app.state.agent_mgr


@router.get("/agents/{agent_id}/alarms")
async def list_alarms(
    agent_id: str,
    alarm_svc: AlarmService = Depends(_get_alarm_svc),
    agent_mgr: AgentManager = Depends(_get_agent_mgr),
    _: str = Depends(get_current_user),
):
    agent = agent_mgr.get_agent(agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    alarms = alarm_svc.list_alarms(agent_id)
    return {"agent_id": agent_id, "alarms": alarms}


@router.post("/agents/{agent_id}/alarms")
async def create_alarm(
    agent_id: str,
    payload: dict,
    alarm_svc: AlarmService = Depends(_get_alarm_svc),
    agent_mgr: AgentManager = Depends(_get_agent_mgr),
    past_actions_svc=Depends(past_actions_svc_dep),
    time_svc=Depends(time_svc_dep),
    _: str = Depends(get_current_user),
):
    agent = agent_mgr.get_agent(agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    alarm_time = payload.get("time")
    if not alarm_time:
        raise HTTPException(status_code=422, detail="Field 'time' is required")
    message = payload.get("message", "")
    time_type = payload.get("time_type", "agent")
    # Issue #310: mirror the dispatch clamp at the REST boundary; set_alarm
    # also enforces it authoritatively.
    message = str(message or "")[:500]
    if time_type not in ("agent", "real"):
        time_type = "agent"
    alarm_id = alarm_svc.set_alarm(agent_id, alarm_time, time_type=time_type, message=message)
    if alarm_id is None:
        raise HTTPException(status_code=422, detail="Alarm time is in the past")
    record_world_mutation(past_actions_svc, agent_id, app_id="__time__",
                          action="created", summary=f"Alarm set via API ({alarm_id})",
                          extra={"alarm_id": alarm_id, "type": "alarm"},
                          time_svc=time_svc)
    return {"agent_id": agent_id, "alarm_id": alarm_id, "time": alarm_time, "message": message}


@router.delete("/alarms/{alarm_id}")
async def cancel_alarm(
    alarm_id: str,
    # Issue #145: bare-id route must name the owning agent; the cancel is
    # scoped to that owner's rows (foreign id -> 404, same as unknown).
    agent_id: str,
    alarm_svc: AlarmService = Depends(_get_alarm_svc),
    past_actions_svc=Depends(past_actions_svc_dep),
    time_svc=Depends(time_svc_dep),
    _: str = Depends(get_current_user),
):
    if not alarm_svc.cancel_alarm(alarm_id, agent_id):
        raise HTTPException(status_code=404, detail="Alarm not found or already triggered")
    record_world_mutation(past_actions_svc, agent_id, app_id="__time__",
                          action="cancelled", summary=f"Alarm cancelled via API ({alarm_id})",
                          extra={"alarm_id": alarm_id, "type": "alarm"},
                          time_svc=time_svc)
    return {"alarm_id": alarm_id, "status": "cancelled"}
