from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from agents_service import AgentManager
from core import NotesManager
from core.agent.command_input import clamp_note_lifetime, truncate_note_title

from ..auth import get_current_user, require_agent_scope
from ..world_audit import past_actions_svc_dep, record_world_mutation, time_svc_dep

router = APIRouter(tags=["notes"], dependencies=[Depends(require_agent_scope)])

# Issue #223: note content is persisted verbatim and re-served in full by the
# encrypted GET path — cap it at write time so it cannot be planted as an
# OOM amplifier. Stays well under the middleware's 1 MiB body budget.
MAX_NOTE_CONTENT_CHARS = 32 * 1024


def _bounded_content(content) -> str:
    text = content if isinstance(content, str) else str(content or "")
    if len(text) > MAX_NOTE_CONTENT_CHARS:
        raise HTTPException(
            status_code=413,
            detail=f"Note content too large (limit {MAX_NOTE_CONTENT_CHARS} chars)",
        )
    return text


def _get_notes_manager(request: Request) -> NotesManager:
    return request.app.state.notes_manager


def _get_agent_mgr(request: Request) -> AgentManager:
    return request.app.state.agent_mgr


@router.get("/agents/{agent_id}/notes")
async def list_notes(
    agent_id: str,
    notes_manager: NotesManager = Depends(_get_notes_manager),
    agent_mgr: AgentManager = Depends(_get_agent_mgr),
    _: str = Depends(get_current_user),
):
    agent = agent_mgr.get_agent(agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    notes = notes_manager.list_notes(agent_id)
    return {
        "agent_id": agent_id,
        "notes": [
            {
                "note_id": n["id"],
                "title": n["title"],
                "content": n["content"],
                "max_interactions": n["max_interactions"],
                "interaction_count": n["interaction_count"],
                "created_at": n["created_at"],
                "updated_at": n["updated_at"],
            }
            for n in notes
        ],
    }


@router.post("/agents/{agent_id}/notes")
async def create_note(
    agent_id: str,
    payload: dict,
    notes_manager: NotesManager = Depends(_get_notes_manager),
    agent_mgr: AgentManager = Depends(_get_agent_mgr),
    past_actions_svc=Depends(past_actions_svc_dep),
    time_svc=Depends(time_svc_dep),
    _: str = Depends(get_current_user),
):
    agent = agent_mgr.get_agent(agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    title = truncate_note_title(payload.get("title", ""))
    content = _bounded_content(payload.get("content", ""))
    # Issues #251/#258: same bounds as the dispatch paths (the manager
    # clamps defensively too, but the echo below must match stored state).
    max_interactions = clamp_note_lifetime(payload.get("max_interactions", 1000))
    note_id = notes_manager.create_note(agent_id, title=title, content=content, max_interactions=max_interactions)
    record_world_mutation(past_actions_svc, agent_id, app_id="__notes__",
                          action="created", summary=f"Note created via API ({note_id})",
                          extra={"note_id": note_id, "type": "notes"},
                          time_svc=time_svc)
    return {"agent_id": agent_id, "note_id": note_id, "title": title, "content": content}


@router.get("/notes/{note_id}")
async def get_note(
    note_id: str,
    # Issue #144: bare-id routes must name the owning agent; access is
    # scoped to that owner's rows (foreign id -> 404, same as unknown).
    agent_id: str,
    notes_manager: NotesManager = Depends(_get_notes_manager),
    _: str = Depends(get_current_user),
):
    note = notes_manager.get_note(note_id, agent_id)
    if note is None:
        raise HTTPException(status_code=404, detail="Note not found")
    return {
        "note_id": note["id"],
        "agent_id": note["agent_id"],
        "title": note["title"],
        "content": note["content"],
        "max_interactions": note["max_interactions"],
        "interaction_count": note["interaction_count"],
        "created_at": note["created_at"],
        "updated_at": note["updated_at"],
    }


@router.put("/notes/{note_id}")
async def update_note(
    note_id: str,
    payload: dict,
    # Issue #144: owner scoping (see GET above).
    agent_id: str,
    notes_manager: NotesManager = Depends(_get_notes_manager),
    past_actions_svc=Depends(past_actions_svc_dep),
    time_svc=Depends(time_svc_dep),
    _: str = Depends(get_current_user),
):
    note = notes_manager.get_note(note_id, agent_id)
    if note is None:
        raise HTTPException(status_code=404, detail="Note not found")
    content = _bounded_content(payload.get("content", ""))
    title = payload.get("title")
    # Issue #251: same title bound as the dispatch paths.
    title = truncate_note_title(title) if title is not None else None
    notes_manager.update_note(note_id, content=content, title=title, agent_id=agent_id)
    record_world_mutation(past_actions_svc, agent_id, app_id="__notes__",
                          action="updated", summary=f"Note updated via API ({note_id})",
                          extra={"note_id": note_id, "type": "notes"},
                          time_svc=time_svc)
    return {"note_id": note_id, "content": content, "title": title}


@router.delete("/notes/{note_id}")
async def delete_note(
    note_id: str,
    # Issue #144: owner scoping (see GET above).
    agent_id: str,
    notes_manager: NotesManager = Depends(_get_notes_manager),
    past_actions_svc=Depends(past_actions_svc_dep),
    time_svc=Depends(time_svc_dep),
    _: str = Depends(get_current_user),
):
    note = notes_manager.get_note(note_id, agent_id)
    if note is None:
        raise HTTPException(status_code=404, detail="Note not found")
    notes_manager.delete_note(note_id, agent_id=agent_id)
    record_world_mutation(past_actions_svc, agent_id, app_id="__notes__",
                          action="deleted", summary=f"Note deleted via API ({note_id})",
                          extra={"note_id": note_id, "type": "notes"},
                          time_svc=time_svc)
    return {"note_id": note_id, "status": "deleted"}


@router.post("/notes/{note_id}/extend")
async def extend_note(
    note_id: str,
    payload: dict,
    # Issue #144: owner scoping (see GET above).
    agent_id: str,
    notes_manager: NotesManager = Depends(_get_notes_manager),
    past_actions_svc=Depends(past_actions_svc_dep),
    time_svc=Depends(time_svc_dep),
    _: str = Depends(get_current_user),
):
    note = notes_manager.get_note(note_id, agent_id)
    if note is None:
        raise HTTPException(status_code=404, detail="Note not found")
    # Issue #562: the dispatch paths int-coerce this field; REST must reject
    # non-integers with 422 instead of persisting them (SQLite keeps TEXT and
    # the readers' int() then wedges every turn). clamp floors/ceils range.
    try:
        max_interactions = clamp_note_lifetime(int(payload.get("max_interactions", 1000)))
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="max_interactions must be an integer")
    notes_manager.extend_note(note_id, max_interactions=max_interactions, agent_id=agent_id)
    record_world_mutation(past_actions_svc, agent_id, app_id="__notes__",
                          action="extended", summary=f"Note lifetime extended via API ({note_id})",
                          extra={"note_id": note_id, "type": "notes"},
                          time_svc=time_svc)
    return {"note_id": note_id, "max_interactions": max_interactions, "status": "extended"}
