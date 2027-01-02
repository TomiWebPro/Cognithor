from __future__ import annotations

import asyncio
import json
from typing import Optional

import secure_db_service.service as _secure_db_service
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool

from agents_service import AgentManager
from agents_service.database import MAX_AGENT_NAME_CHARS
from core.agent.command_input import is_paused, paused_error

from ..agent_runs import (
    event_log_for,
    keep_run_events,
    DEFAULT_MAX_TURNS,
    DEFAULT_RUN_PROMPT,
    DEFAULT_TIMEOUT_SECONDS,
    MAX_SYSTEM_PROMPT_CHARS,
    MAX_TIMEOUT_SECONDS,
    MAX_TOKENS_CAP,
    MAX_TURNS_CAP,
    AgentRunRegistry,
    RunCapacityError,
    build_agent_runner,
    max_goal_chars,
)
from ..world_audit import (
    past_actions_svc_dep,
    record_world_mutation,
    time_svc_dep,
)
from ..auth import get_current_user, require_agent_scope
from ..database import ApiConfigManager
from ..dependencies import get_config_mgr
from ..plain_words import MAX_TEXTS, NoLightModel, reword
from ..run_events import RunEventLog
from ..encryption import encrypt_payload

router = APIRouter(tags=["agents"], dependencies=[Depends(require_agent_scope)])


def _get_agent_mgr(request: Request) -> AgentManager:
    return request.app.state.agent_mgr


@router.get("/agents")
async def list_agents(
    agent_mgr: AgentManager = Depends(_get_agent_mgr),
    config_mgr: ApiConfigManager = Depends(get_config_mgr),
    current_user: str = Depends(get_current_user),
):
    agents = agent_mgr.list_agents()
    if not config_mgr.is_admin(current_user):
        agents = [a for a in agents if a.owner == current_user]
    return [vars(a) for a in agents]


@router.get("/agents/runtime")
async def list_agents_runtime(
    agent_mgr: AgentManager = Depends(_get_agent_mgr),
    request: Request = None,
    config_mgr: ApiConfigManager = Depends(get_config_mgr),
    current_user: str = Depends(get_current_user),
):
    def build_runtime_list():
        agents = agent_mgr.list_agents()
        if not config_mgr.is_admin(current_user):
            agents = [a for a in agents if a.owner == current_user]
        if not agents:
            return []
        agent_ids = [a.agent_id for a in agents]

        past_actions_svc = getattr(request.app.state, "past_actions_svc", None) if request else None
        notes_mgr = getattr(request.app.state, "notes_manager", None) if request else None
        diary_svc = getattr(request.app.state, "diary_svc", None) if request else None
        alarm_svc = getattr(request.app.state, "alarm_svc", None) if request else None
        app_tab_mgr = getattr(request.app.state, "app_tab_mgr", None) if request else None
        agent_app_mgr = getattr(request.app.state, "agent_app_mgr", None) if request else None

        batch_past = past_actions_svc.batch_get_recent_actions(agent_ids, 5) if past_actions_svc else {}
        # Issue #315: preview-shaped batches — no full diary/note bodies cross
        # the wire for a count + 200-char preview.
        batch_notes = notes_mgr.batch_note_previews(agent_ids) if notes_mgr and hasattr(notes_mgr, "batch_note_previews") else (notes_mgr.batch_list_notes(agent_ids) if notes_mgr else {})
        batch_diary_counts = diary_svc.batch_counts(agent_ids) if diary_svc and hasattr(diary_svc, "batch_counts") else {}
        batch_diary_latest = diary_svc.batch_latest_previews(agent_ids) if diary_svc and hasattr(diary_svc, "batch_latest_previews") else {}
        batch_alarms = alarm_svc.batch_list_alarms(agent_ids) if alarm_svc else {}
        batch_tabs = app_tab_mgr.batch_list_open_apps(agent_ids) if app_tab_mgr else {}
        batch_apps = agent_app_mgr.batch_list_agent_apps(agent_ids) if agent_app_mgr else {}

        results = []
        for a in agents:
            aid = a.agent_id
            result = {"agent": vars(a)}

            records = batch_past.get(aid, [])
            result["recent_actions"] = [
                {"role": r.role, "summary": r.summary, "content": (r.content or "")[:200], "created_at": r.created_at}
                for r in records
            ]

            notes = batch_notes.get(aid, [])
            result["notes"] = [
                {"id": n["id"], "title": n["title"], "content": (n["content"] or "")[:200], "created_at": n["created_at"]}
                for n in notes
            ]
            result["notes_count"] = len(result["notes"])

            # entries[0].content[:200] on the full batch == the SQL head slice.
            result["diary_count"] = batch_diary_counts.get(aid, 0)
            result["latest_diary"] = batch_diary_latest.get(aid)

            alarms = batch_alarms.get(aid, [])
            result["alarms"] = alarms
            result["alarms_count"] = len(alarms)

            tabs = batch_tabs.get(aid, [])
            result["open_tabs"] = [
                {"tab_id": t.id, "app_id": t.app_id, "label": t.tab_label, "persistent": t.is_persistent}
                for t in tabs
            ]

            apps = batch_apps.get(aid, [])
            result["installed_apps_count"] = len(apps)
            result["enabled_apps_count"] = sum(1 for a in apps if a.is_enabled)

            result["context_window"] = a.context_window

            results.append(result)

        return results

    return await run_in_threadpool(build_runtime_list)


@router.get("/agents/{agent_id}/runtime")
async def get_agent_runtime(
    agent_id: str,
    agent_mgr: AgentManager = Depends(_get_agent_mgr),
    request: Request = None,
    _: str = Depends(get_current_user),
):
    def build_runtime():
        existing = agent_mgr.get_agent(agent_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Agent not found")
        return _build_runtime(existing, agent_mgr, request)

    return await run_in_threadpool(build_runtime)


@router.get("/agents/{agent_id}/context")
async def get_agent_context(
    agent_id: str,
    agent_mgr: AgentManager = Depends(_get_agent_mgr),
    _: str = Depends(get_current_user),
):
    existing = agent_mgr.get_agent(agent_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Agent not found")

    return {
        "context": existing.last_context or "",
        "last_updated": existing.last_context_updated_at,
    }


def _run_registry(request: Request) -> AgentRunRegistry:
    registry = getattr(request.app.state, "agent_run_registry", None)
    if registry is None:
        registry = AgentRunRegistry()
        request.app.state.agent_run_registry = registry
    return registry


def _event_log(request: Request) -> RunEventLog:
    """The shared live run-event log (issue #355), lazily attached."""
    return event_log_for(request.app.state)


def _bounded_int(payload: dict, key: str, default: int, minimum: int, maximum: int) -> int:
    raw = payload.get(key, default)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail=f"'{key}' must be an integer")
    return max(minimum, min(maximum, value))


def _bounded_float(payload: dict, key: str, default: float, minimum: float, maximum: float) -> float:
    raw = payload.get(key, default)
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail=f"'{key}' must be a number")
    return max(minimum, min(maximum, value))


def _run_options(payload: dict) -> dict:
    """Validate + clamp the bounded run options (issue #340)."""
    goal = payload.get("goal")
    if not isinstance(goal, str) or not goal.strip():
        raise HTTPException(status_code=422, detail="Field 'goal' is required")
    goal = goal.strip()[:max_goal_chars()]

    system_prompt = payload.get("system_prompt", "")
    if system_prompt is None:
        system_prompt = ""
    if not isinstance(system_prompt, str):
        raise HTTPException(status_code=422, detail="'system_prompt' must be a string")
    system_prompt = system_prompt[:MAX_SYSTEM_PROMPT_CHARS]

    max_tokens = None
    if payload.get("max_tokens") is not None:
        max_tokens = _bounded_int(payload, "max_tokens", 1024, 1, MAX_TOKENS_CAP)

    return {
        "goal": goal,
        "system_prompt": system_prompt,
        "temperature": _bounded_float(payload, "temperature", 0.7, 0.0, 2.0),
        "max_tokens": max_tokens,
        "max_turns": _bounded_int(payload, "max_turns", DEFAULT_MAX_TURNS, 1, MAX_TURNS_CAP),
        "max_seconds": _bounded_float(
            payload, "timeout_seconds", DEFAULT_TIMEOUT_SECONDS,
            1.0, MAX_TIMEOUT_SECONDS),
    }


def _run_goal_in_worker(
    runner,
    agent_id: str,
    options: dict,
    should_cancel,
    run_id: Optional[str] = None,
    event_log=None,
) -> dict:
    """Execute the blocking turn loop outside the event loop.

    Clear any inherited connection scope before opening a worker-local
    connection. Record the goal on the same worker as the turn loop.

    Issue #355: when a run id + event log are given, the runner emits the
    live event lane (run/turn/inference/tool markers) into the log.
    """
    token = _secure_db_service._request_cnx.set((None, None))
    try:
        runner.record_user_event(agent_id, options["goal"])
        if run_id is not None and event_log is not None:
            runner.event_sink = lambda rid, etype, data: event_log.append(
                rid, agent_id, etype, data)
        # The goal only reaches the model through the past-actions tab, whose
        # lines are truncated to ~100 chars - so long goals arrived cut off and
        # models replied "please resend". Deliver the full goal (plus the JSON
        # protocol when the caller sent no system prompt) as the leading text.
        prompt = options["system_prompt"] or DEFAULT_RUN_PROMPT
        goal_block = f"Goal: {options['goal']}"
        effective_prompt = f"{goal_block}\n\n{prompt}" if prompt else goal_block
        return runner.run_loop(
            agent_id,
            system_prompt=effective_prompt,
            temperature=options["temperature"],
            max_tokens=options["max_tokens"],
            max_turns=options["max_turns"],
            max_seconds=options["max_seconds"],
            should_cancel=should_cancel,
            run_id=run_id,
        )
    finally:
        _secure_db_service._request_cnx.reset(token)


@router.post("/agents/{agent_id}/runs")
async def create_agent_run(
    agent_id: str,
    payload: dict,
    request: Request,
    agent_mgr: AgentManager = Depends(_get_agent_mgr),
    _: str = Depends(get_current_user),
    background: bool = False,
    background_tasks: BackgroundTasks = None,
):
    """Run a bounded goal, with an option to return its ID immediately."""
    existing = agent_mgr.get_agent(agent_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    if is_paused(existing):
        raise HTTPException(status_code=409, detail=paused_error(agent_id))

    options = _run_options(payload)
    registry = _run_registry(request)
    event_log = _event_log(request)
    try:
        run = registry.create(agent_id=agent_id, goal=options["goal"], on_evict=event_log.discard)
    except RunCapacityError:
        raise HTTPException(status_code=503, detail="Too many active runs")
    if background:
        background_tasks.add_task(_execute_run, request.app.state, registry, run, options, event_log, True)
        return JSONResponse(run.as_dict(), status_code=202)
    return await _execute_run(request.app.state, registry, run, options, event_log, False)


async def _execute_run(state, registry, run, options, event_log, background):
    agent_id = run.agent_id
    try:
        runner = build_agent_runner(state)
        summary = await run_in_threadpool(
            _run_goal_in_worker,
            runner,
            agent_id,
            options,
            lambda: registry.is_cancelled(run.run_id),
            run.run_id,
            event_log,
        )
    except Exception as exc:
        registry.finish(
            run.run_id, "failed",
            error=f"Agent run failed ({type(exc).__name__})",
        )
        keep_run_events(registry, event_log, run)
        if background:
            return
        raise HTTPException(status_code=500, detail="Agent run failed") from exc

    finished = registry.finish(
        run.run_id, summary.get("status", "completed"), summary=summary)
    keep_run_events(registry, event_log, run)
    if finished is None:  # registry full/evicted while the run executed
        payload = {
            "run_id": run.run_id,
            "agent_id": agent_id,
            "goal": options["goal"],
            "status": summary.get("status", "completed"),
            "error": None,
        }
        payload.update({k: v for k, v in summary.items() if k != "status"})
        return payload
    return finished.as_dict()


@router.get("/agents/{agent_id}/runs")
async def latest_agent_run(agent_id: str, request: Request,
                           agent_mgr: AgentManager = Depends(_get_agent_mgr),
                           _: str = Depends(get_current_user)):
    if agent_mgr.get_agent(agent_id) is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    run = _run_registry(request).latest(agent_id)
    return {"run": run.as_dict() if run else None}


@router.get("/agents/{agent_id}/run-history")
async def agent_run_history(
    agent_id: str,
    request: Request,
    agent_mgr: AgentManager = Depends(_get_agent_mgr),
    _: str = Depends(get_current_user),
    limit: int = 50,
):
    """What the agent has run, newest first: enough to list and pick one."""
    if agent_mgr.get_agent(agent_id) is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    registry = _run_registry(request)
    runs = await run_in_threadpool(registry.history, agent_id, max(1, min(limit, 200)))
    return {"runs": [{
        "run_id": run.run_id,
        "goal": run.goal[:500],
        "status": run.status,
        "created_at": run.created_at,
        "updated_at": run.updated_at,
        "turn_count": run.summary.get("turn_count"),
        "final_response": str(run.summary.get("final_response") or "")[:500],
    } for run in runs]}


@router.get("/agents/{agent_id}/actions")
async def agent_past_actions(
    agent_id: str,
    request: Request,
    agent_mgr: AgentManager = Depends(_get_agent_mgr),
    _: str = Depends(get_current_user),
    limit: int = 100,
):
    """The stored past actions in full, oldest first. The runtime view cuts them."""
    if agent_mgr.get_agent(agent_id) is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    service = getattr(request.app.state, "past_actions_svc", None)
    if service is None:
        return {"actions": []}
    records = await run_in_threadpool(
        service.get_recent_actions, agent_id, max(1, min(limit, 500)))
    return {"actions": [{
        "role": r.role, "app_id": r.app_id, "summary": r.summary,
        "content": r.content, "created_at": r.created_at,
    } for r in records]}


@router.get("/agents/{agent_id}/runs/{run_id}")
async def get_agent_run(
    agent_id: str,
    run_id: str,
    request: Request,
    agent_mgr: AgentManager = Depends(_get_agent_mgr),
    _: str = Depends(get_current_user),
):
    if agent_mgr.get_agent(agent_id) is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    run = _run_registry(request).get(run_id, agent_id=agent_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")
    return run.as_dict()


@router.get("/agents/{agent_id}/runs/{run_id}/events")
async def stream_agent_run_events(
    agent_id: str,
    run_id: str,
    request: Request,
    agent_mgr: AgentManager = Depends(_get_agent_mgr),
    _: str = Depends(get_current_user),
    after_seq: int = 0,
    limit: int = 200,
    follow: bool = False,
):
    """Replay the live run-event lane as SSE (issue #355).

    Versioned schema (``v``), monotonically increasing ``seq`` per event for
    ordering, ``after_seq`` replay for reconnects, ``limit`` backpressure.
    Secrets are redacted at log time; the payload never carries provider
    credentials or hidden chain-of-thought (only buffered, observable facts).
    Cross-agent reads 404 via the run record's own ownership check.
    """
    if agent_mgr.get_agent(agent_id) is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    if _run_registry(request).get(run_id, agent_id=agent_id) is None:
        raise HTTPException(status_code=404, detail="Run not found")
    try:
        after = max(0, int(after_seq))
    except (TypeError, ValueError):
        after = 0
    log = _event_log(request)
    registry = _run_registry(request)
    key = getattr(request.state, "transport_key", None)
    aad = getattr(request.state, "transport_aad", None)
    if key is not None:
        request.state.encrypted_event_stream = True

    # Nothing live for this run (server restarted, or it was evicted from
    # memory): replay what was stored when it finished.
    kept = [] if log.latest_seq(run_id) else await run_in_threadpool(registry.kept_events, run_id)

    def read(cursor):
        if kept:
            page = max(1, min(limit, 1000))
            return [e for e in kept if e["seq"] > cursor and e["agent_id"] == agent_id][:page]
        return log.read(run_id, agent_id, cursor, limit)

    async def generate():
        cursor = after
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 15
        heartbeat_at = loop.time() + 5
        while True:
            events = read(cursor)
            for event in events:
                payload = json.dumps(event)
                if key is not None:
                    payload = json.dumps(encrypt_payload(payload, key, aad))
                yield f"id: {event['seq']}\nevent: {event['type']}\ndata: {payload}\n\n"
                cursor = event["seq"]
            if not follow:
                return
            if loop.time() >= deadline and log.latest_seq(run_id) <= cursor:
                return
            run = registry.get(run_id, agent_id=agent_id)
            if run is None or (run.status != "running" and log.latest_seq(run_id) <= cursor):
                return
            if not events:
                if loop.time() >= heartbeat_at:
                    yield ": keep-alive\n\n"
                    heartbeat_at = loop.time() + 5
                await asyncio.sleep(0.35)

    return StreamingResponse(
        generate(), media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.post("/agents/{agent_id}/plain-words")
async def reword_agent_thoughts(
    agent_id: str,
    payload: dict,
    request: Request,
    agent_mgr: AgentManager = Depends(_get_agent_mgr),
    _: str = Depends(get_current_user),
):
    """Put an agent's thoughts into plain words with a light model.

    Used by the frontend's Orbit view, only when its user switched it on,
    because it spends tokens on the agent's provider. Reads and changes nothing
    of the agent's own memory.
    """
    agent = agent_mgr.get_agent(agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    texts = payload.get("texts")
    if (
        not isinstance(texts, list)
        or not 1 <= len(texts) <= MAX_TEXTS
        or not all(isinstance(t, str) and t.strip() for t in texts)
    ):
        raise HTTPException(
            status_code=400, detail=f"texts must be 1 to {MAX_TEXTS} non-empty strings")
    language, model = payload.get("language") or "en", payload.get("model") or None
    if not isinstance(language, str) or not (model is None or isinstance(model, str)):
        raise HTTPException(status_code=400, detail="language and model must be strings")
    try:
        return await run_in_threadpool(
            reword, request.app.state.endpoint_mgr, agent, texts, language, model)
    except NoLightModel:
        # Not an error: the caller keeps its own fixed wording.
        return {"model": None, "items": []}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.post("/agents/{agent_id}/runs/{run_id}/cancel")
async def cancel_agent_run(
    agent_id: str,
    run_id: str,
    request: Request,
    agent_mgr: AgentManager = Depends(_get_agent_mgr),
    _: str = Depends(get_current_user),
):
    if agent_mgr.get_agent(agent_id) is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    run = _run_registry(request).request_cancel(run_id, agent_id=agent_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")
    return run.as_dict()



def _build_runtime(agent, agent_mgr: AgentManager, request: Request) -> dict:
    result = {"agent": vars(agent)}

    past_actions_svc = getattr(request.app.state, "past_actions_svc", None) if request else None
    if past_actions_svc is not None:
        records = past_actions_svc.get_recent_actions(agent.agent_id, max_count=5)
        result["recent_actions"] = [
            {"role": r.role, "summary": r.summary, "content": (r.content or "")[:200], "created_at": r.created_at}
            for r in records
        ]
    else:
        result["recent_actions"] = []

    notes_mgr = getattr(request.app.state, "notes_manager", None) if request else None
    if notes_mgr is not None:
        # Issue #315: preview rows (substr in SQL) carry the same 200-char
        # heads the old slice produced, without the full bodies.
        if hasattr(notes_mgr, "list_note_previews"):
            notes = notes_mgr.list_note_previews(agent.agent_id)
        else:
            notes = notes_mgr.list_notes(agent.agent_id)
        result["notes"] = [
            {"id": n["id"], "title": n["title"], "content": (n["content"] or "")[:200], "created_at": n["created_at"]}
            for n in (notes or [])
        ]
        result["notes_count"] = len(result["notes"])
    else:
        result["notes"] = []
        result["notes_count"] = 0

    diary_svc = getattr(request.app.state, "diary_svc", None) if request else None
    if diary_svc is not None:
        if hasattr(diary_svc, "get_latest_preview"):
            result["diary_count"] = diary_svc.count_entries(agent.agent_id)
            result["latest_diary"] = diary_svc.get_latest_preview(agent.agent_id)
        else:
            entries = diary_svc.list_entries(agent.agent_id)
            result["diary_count"] = len(entries) if entries else 0
            result["latest_diary"] = entries[0].content[:200] if entries else None
    else:
        result["diary_count"] = 0
        result["latest_diary"] = None

    alarm_svc = getattr(request.app.state, "alarm_svc", None) if request else None
    if alarm_svc is not None:
        alarms = alarm_svc.list_alarms(agent.agent_id)
        result["alarms"] = alarms or []
        result["alarms_count"] = len(result["alarms"])
    else:
        result["alarms"] = []
        result["alarms_count"] = 0

    app_tab_mgr = getattr(request.app.state, "app_tab_mgr", None) if request else None
    if app_tab_mgr is not None:
        tabs = app_tab_mgr.list_open_apps(agent.agent_id)
        result["open_tabs"] = [
            {"tab_id": t.id, "app_id": t.app_id, "label": t.tab_label, "persistent": t.is_persistent}
            for t in (tabs or [])
        ]
    else:
        result["open_tabs"] = []

    agent_app_mgr = getattr(request.app.state, "agent_app_mgr", None) if request else None
    if agent_app_mgr is not None:
        apps = agent_app_mgr.list_agent_apps(agent.agent_id)
        result["installed_apps_count"] = len(apps) if apps else 0
        result["enabled_apps_count"] = sum(1 for a in (apps or []) if a.is_enabled)
    else:
        result["installed_apps_count"] = 0
        result["enabled_apps_count"] = 0

    result["context_window"] = agent.context_window

    return result


@router.get("/agents/{agent_id}")
async def get_agent(
    agent_id: str,
    agent_mgr: AgentManager = Depends(_get_agent_mgr),
    _: str = Depends(get_current_user),
):
    record = agent_mgr.get_agent(agent_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    return vars(record)


@router.post("/agents")
async def create_agent(
    payload: dict,
    agent_mgr: AgentManager = Depends(_get_agent_mgr),
    current_user: str = Depends(get_current_user),
):
    name = payload.get("name")
    if not name:
        raise HTTPException(status_code=422, detail="Field 'name' is required")
    # Issue #421: the name is prepended to every prompt; bound it at the
    # write boundary (the manager also clamps defensively).
    if len(str(name)) > MAX_AGENT_NAME_CHARS:
        raise HTTPException(
            status_code=422,
            detail=f"'name' must be at most {MAX_AGENT_NAME_CHARS} characters")
    context_window = payload.get("context_window", 1_000_000)
    try:
        context_window = int(context_window)
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="'context_window' must be an integer")
    max_past_actions = payload.get("max_past_actions", 2000)
    try:
        max_past_actions = int(max_past_actions)
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="'max_past_actions' must be an integer")
    if max_past_actions < 3:
        raise HTTPException(status_code=422, detail="'max_past_actions' must be at least 3")
    agent_can_change = payload.get("agent_can_change_max_past_actions", False)
    show_time = payload.get("show_time", True)
    record = agent_mgr.create_agent(
        name=name,
        context_window=context_window,
        model_ref=payload.get("model_ref"),
        backup_model_ref=payload.get("backup_model_ref"),
        max_past_actions=max_past_actions,
        agent_can_change_max_past_actions=agent_can_change,
        show_time=show_time,
        owner=current_user,
    )
    return vars(record)


@router.put("/agents/{agent_id}")
async def update_agent(
    agent_id: str,
    payload: dict,
    agent_mgr: AgentManager = Depends(_get_agent_mgr),
    past_actions_svc=Depends(past_actions_svc_dep),
    time_svc=Depends(time_svc_dep),
    _: str = Depends(get_current_user),
):
    context_window = payload.get("context_window")
    if context_window is not None:
        try:
            context_window = int(context_window)
        except (TypeError, ValueError):
            raise HTTPException(status_code=422, detail="'context_window' must be an integer")
    max_past_actions = payload.get("max_past_actions")
    if max_past_actions is not None:
        try:
            max_past_actions = int(max_past_actions)
        except (TypeError, ValueError):
            raise HTTPException(status_code=422, detail="'max_past_actions' must be an integer")
        if max_past_actions < 3:
            raise HTTPException(status_code=422, detail="'max_past_actions' must be at least 3")
    agent_can_change = payload.get("agent_can_change_max_past_actions")
    show_time = payload.get("show_time")
    status = payload.get("status")
    if payload.get("name") is not None and len(str(payload.get("name"))) > MAX_AGENT_NAME_CHARS:
        raise HTTPException(
            status_code=422,
            detail=f"'name' must be at most {MAX_AGENT_NAME_CHARS} characters")
    record = agent_mgr.update_agent(
        agent_id=agent_id,
        name=payload.get("name"),
        context_window=context_window,
        model_ref=payload.get("model_ref"),
        backup_model_ref=payload.get("backup_model_ref"),
        max_past_actions=max_past_actions,
        agent_can_change_max_past_actions=agent_can_change,
        show_time=show_time,
        status=status,
    )
    if record is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    # Issues #335/#489: status and world-flags reshape (or freeze) the whole
    # tab world with no replayable command; leave one cause row naming the
    # changed fields so the simulator gap is at least observable.
    changed = sorted(
        key for key, marker in (
            ("status", status), ("context_window", context_window),
            ("max_past_actions", max_past_actions),
            ("agent_can_change_max_past_actions", agent_can_change),
            ("show_time", show_time),
        )
        if marker is not None
    )
    if changed:
        record_world_mutation(
            past_actions_svc, agent_id,
            app_id="__context_window__" if "status" not in changed else None,
            action="status_set" if changed == ["status"] else "flags_set",
            summary=f"Agent updated via API ({', '.join(changed)})",
            extra={"type": "agent", "fields": changed},
            time_svc=time_svc,
        )
    return vars(record)


@router.delete("/agents/{agent_id}")
async def delete_agent(
    agent_id: str,
    agent_mgr: AgentManager = Depends(_get_agent_mgr),
    request: Request = None,
    _: str = Depends(get_current_user),
):
    # Issue #514: record the operator deletion as the cause, then remove
    # the whole agent-scoped world in one shared helper (no orphan tabs,
    # notes, alarms or past actions; no live alarms for a dead id).
    record_world_mutation(
        getattr(request.app.state, "past_actions_svc", None)
        if request is not None else None,
        agent_id, app_id=None, action="deleted",
        summary="Agent deleted via API", extra={"type": "agent"},
        time_svc=getattr(request.app.state, "time_svc", None)
        if request is not None else None,
    )
    if not agent_mgr.delete_agent_cascade(agent_id):
        raise HTTPException(status_code=404, detail="Agent not found")
    return {"deleted": True}
