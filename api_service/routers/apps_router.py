from __future__ import annotations

import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool

logger = logging.getLogger(__name__)

from agents_service import AgentManager
from apps_service import (
    APP_GROUPS, APP_SETS, AppRegistry, AgentAppManager, get_app_set, install_app_set, validate_icon,
)
from core.agent.command_input import error_result, strip_reserved_action_keys

from ..auth import get_current_user, require_admin, require_agent_scope
from ..world_audit import (
    past_actions_svc_dep,
    record_global_mutation,
    record_world_mutation,
    time_svc_dep,
)

router = APIRouter(tags=["apps"], dependencies=[Depends(require_agent_scope)])


def _get_app_registry(request: Request) -> AppRegistry:
    return request.app.state.app_registry


def _get_agent_app_mgr(request: Request) -> AgentAppManager:
    return request.app.state.agent_app_mgr


def _get_app_tab_mgr(request: Request):
    return request.app.state.app_tab_mgr


def _get_agent_mgr(request: Request) -> AgentManager:
    return request.app.state.agent_mgr


def _all_agent_ids(agent_mgr) -> list:
    try:
        return [a.agent_id for a in agent_mgr.list_agents()]
    except Exception:
        return []


# Issue #354 (backend half): scoped human-action gateway for communication
# parity. The frontend vision (Cognithorin ACHIEVING_VISION.md §8) sketches
# ``POST .../capabilities/{app}/actions/{action}`` as "human action through
# the same app path". This route is that path on the app-shaped surface:
# same install/enable gate, same handler ``execute``, same config injection,
# same tab-ops funnel and same past-action provenance as both dispatch paths.
# The allowlist is the safe subset: offline, agent-scoped, bounded messaging
# ops only. File/network/shell/code tools stay agent-only (observed, never
# driven); destructive ops (delete/clear) are excluded so a human composer
# cannot wipe the bus it is reading.
HUMAN_ACTION_ALLOWLIST = {
    "agent_mail": {"inbox", "sent", "read", "ack", "send", "reply"},
    "agent_chat": {"poll", "send"},
}

# The human's own address on those two buses. The gateway above acts *as an
# agent*; this one lets a person write to agents, and be answered, as themself.
PLAYER_ID = "player"


@router.post("/player/apps/{app_id}/actions/{action}")
async def run_player_action(
    app_id: str,
    action: str,
    payload: dict,
    agent_mgr: AgentManager = Depends(_get_agent_mgr),
    agent_app_mgr: AgentAppManager = Depends(_get_agent_app_mgr),
    app_tab_mgr=Depends(_get_app_tab_mgr),
    _: str = Depends(get_current_user),
):
    """One communication op under the player's own address."""
    def execute_action():
        if action not in HUMAN_ACTION_ALLOWLIST.get(app_id, ()):
            raise HTTPException(
                status_code=403,
                detail=f"Action '{action}' on app '{app_id}' is not human-drivable")
        handler = app_tab_mgr.get_handler(app_id)
        if handler is None:
            raise HTTPException(
                status_code=404, detail=f"No handler registered for app: {app_id}")
        params = payload.get("params", payload)
        params = strip_reserved_action_keys(params if isinstance(params, dict) else {})
        params["agent_id"] = PLAYER_ID
        params["op"] = action
        # Mail lists carry their bodies here: a sender cannot `read` what it sent.
        params["_bodies"] = True
        if action == "send":
            to = str(params.get("to") or "")
            record = agent_app_mgr.get_agent_app(to, app_id) if agent_mgr.get_agent(to) else None
            if record is None or not record.is_enabled:
                raise HTTPException(
                    status_code=409,
                    detail=f"'{to}' cannot receive this: no such agent, or the app is not enabled for it")
        try:
            return handler.execute(params)
        except Exception as exc:
            return {"success": False, "error": f"handler exception: {type(exc).__name__}: {exc}"[:300],
                    "app_id": app_id, "op": action}

    return await run_in_threadpool(execute_action)


@router.post("/agents/{agent_id}/apps/{app_id}/actions/{action}")
async def run_human_action(
    agent_id: str,
    app_id: str,
    action: str,
    payload: dict,
    agent_mgr: AgentManager = Depends(_get_agent_mgr),
    agent_app_mgr: AgentAppManager = Depends(_get_agent_app_mgr),
    app_tab_mgr=Depends(_get_app_tab_mgr),
    past_actions_svc=Depends(past_actions_svc_dep),
    time_svc=Depends(time_svc_dep),
    _: str = Depends(get_current_user),
):
    """Drive one allowlisted communication op as the agent, via the agent path."""
    def execute_action():
        import json as _json

        agent = agent_mgr.get_agent(agent_id)
        if agent is None:
            raise HTTPException(status_code=404, detail="Agent not found")
        allowed = HUMAN_ACTION_ALLOWLIST.get(app_id)
        if allowed is None or action not in allowed:
            raise HTTPException(
                status_code=403,
                detail=f"Action '{action}' on app '{app_id}' is not human-drivable",
            )
        if app_id is None or app_id.startswith("__"):
            raise HTTPException(status_code=403, detail="System apps are not human-drivable")
        record = agent_app_mgr.get_agent_app(agent_id, app_id)
        if record is None or not record.is_enabled:
            raise HTTPException(
                status_code=409,
                detail=f"App '{app_id}' is not installed or not enabled for this agent")
        handler = app_tab_mgr.get_handler(app_id)
        if handler is None:
            raise HTTPException(
                status_code=404, detail=f"No handler registered for app: {app_id}")

        params = payload.get("params", payload) if isinstance(payload, dict) else {}
        if not isinstance(params, dict):
            params = {}
        params = strip_reserved_action_keys(params)
        params["agent_id"] = agent_id
        params["op"] = action
        if record.config:
            try:
                params["_app_config"] = _json.loads(record.config)
            except (ValueError, TypeError):
                pass
        try:
            result = handler.execute(params)
        except Exception as exc:  # same isolation as _do_execute (#047)
            err = f"{type(exc).__name__}: {exc}"
            result = {"success": False, "error": f"handler exception: {err[:300]}",
                      "app_id": app_id, "op": action}
        if not isinstance(result, dict):
            result = {"success": False,
                      "error": f"handler returned non-dict result: {type(result).__name__}",
                      "app_id": app_id, "op": action}
        # Same tab-ops funnel both dispatch paths use, so the agent's tabs and
        # the human's composer observe identical world changes.
        try:
            app_tab_mgr.process_tab_operations(result, agent_id)
        except Exception:
            logger.exception("Human action tab operations failed for %s", app_id)
        # Same provenance hook the dispatch paths record (#169).
        summary = None
        try:
            summary = handler.get_action_summary(params, result)
        except Exception:
            summary = None
        if summary is None:
            summary = result.get("past_action_summary")
        if past_actions_svc is not None:
            try:
                past_actions_svc.record_action(
                    agent_id, "assistant", _json.dumps(result),
                    app_id=app_id, summary=summary, time_svc=time_svc,
                )
            except Exception:
                logger.exception("Human action audit write failed for %s", app_id)
        return result


    return await run_in_threadpool(execute_action)


# Issues #252/#255: per-agent app records carry `config`, a raw JSON string
# that for live apps holds secrets (http_api `headers` with an
# `Authorization: Bearer …` secret, notify `api_key`). Every GET/install and
# write route echoed it verbatim to any JWT holder via `vars(record)`.
# Redact response-side only: a sentinel is never written back by PUT.
def _redact_agent_app(record) -> dict:
    data = dict(vars(record))
    if data.get("config") not in (None, ""):
        data["config"] = "[redacted]"
    return data


@router.get("/apps")
async def list_apps(
    app_registry: AppRegistry = Depends(_get_app_registry),
    _: str = Depends(get_current_user),
):
    apps = app_registry.list_available_apps()
    return [vars(a) for a in apps]


@router.get("/apps/all")
async def list_all_apps(
    app_registry: AppRegistry = Depends(_get_app_registry),
    _: str = Depends(get_current_user),
):
    apps = app_registry.list_apps()
    return [vars(a) for a in apps]


@router.get("/apps/{app_id}")
async def get_app(
    app_id: str,
    app_registry: AppRegistry = Depends(_get_app_registry),
    _: str = Depends(get_current_user),
):
    record = app_registry.get_app(app_id)
    if record is None:
        raise HTTPException(status_code=404, detail="App not found")
    return vars(record)


@router.get("/apps/{app_id}/config-schema")
def get_app_config_schema(
    app_id: str,
    app_registry: AppRegistry = Depends(_get_app_registry),
    app_tab_mgr=Depends(_get_app_tab_mgr),
    _: str = Depends(get_current_user),
):
    record = app_registry.get_app(app_id)
    if record is None:
        raise HTTPException(status_code=404, detail="App not found")
    # Issue #477: the handler-level get_config_schema() hook is the documented
    # dynamic schema source; consult the live handler first so a dynamic
    # schema is actually served, falling back to the static manifest.
    try:
        handler = app_tab_mgr.get_handler(app_id)
        dynamic = handler.get_config_schema() if handler is not None else []
        if dynamic:
            return {"app_id": app_id, "config_schema": dynamic}
    except Exception:
        pass
    schema = []
    if record.manifest:
        try:
            manifest = json.loads(record.manifest) if isinstance(record.manifest, str) else record.manifest
            schema = manifest.get("config_schema", [])
        except (json.JSONDecodeError, TypeError):
            pass
    return {"app_id": app_id, "config_schema": schema}


@router.post("/apps", dependencies=[Depends(require_admin)])
async def register_app(
    payload: dict,
    app_registry: AppRegistry = Depends(_get_app_registry),
    _: str = Depends(get_current_user),
):
    from apps_service import AppManifest, AppParameter

    manifest = AppManifest(
        app_id=payload.get("app_id", ""),
        name=payload.get("name", ""),
        description=payload.get("description", ""),
        version=payload.get("version", "1.0.0"),
        author=payload.get("author", "custom"),
        icon=payload.get("icon", "◆"),
        parameters=[
            AppParameter(**p) if isinstance(p, dict) else p
            for p in payload.get("parameters", [])
        ],
        outputs=[
            AppParameter(**o) if isinstance(o, dict) else o
            for o in payload.get("outputs", [])
        ],
        requires_confirmation=payload.get("requires_confirmation", False),
        timeout_seconds=payload.get("timeout_seconds", 30),
    )
    manifest.type = "custom"
    if not manifest.name:
        raise HTTPException(status_code=422, detail="Field 'name' is required")
    if not manifest.app_id:
        manifest.app_id = manifest.name.lower().replace(" ", "_")
    # Issue #330: a DB-only capability with no handler is a phantom tool —
    # advertised in __list_apps__ but failing every execute with "No handler
    # registered". Require the sanctioned manifest.py + handler.py contract
    # on disk before inserting the registry row.
    from pathlib import Path as _Path
    _apps_dir = _Path(__file__).resolve().parent.parent.parent / "apps"
    _app_dir = _apps_dir / manifest.app_id
    if not (_app_dir / "manifest.py").is_file() or not (_app_dir / "handler.py").is_file():
        raise HTTPException(
            status_code=422,
            detail=(f"App '{manifest.app_id}' has no manifest.py + handler.py "
                    "under apps/; register on-disk capability code first"),
        )
    if manifest.icon and not validate_icon(manifest.icon):
        raise HTTPException(status_code=422, detail="Field 'icon' must be a single character or emoji (1-2 unicode code points)")
    record = app_registry.register_app(
        manifest,
        directory=payload.get("directory"),
    )
    return vars(record)


@router.delete("/apps/{app_id}", dependencies=[Depends(require_admin)])
async def unregister_app(
    app_id: str,
    app_registry: AppRegistry = Depends(_get_app_registry),
    agent_mgr: AgentManager = Depends(_get_agent_mgr),
    past_actions_svc=Depends(past_actions_svc_dep),
    time_svc=Depends(time_svc_dep),
    _: str = Depends(get_current_user),
):
    existing = app_registry.get_app(app_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="App not found")
    app_registry.unregister_app(app_id)
    # Issue #492: a global registry delete reshapes every agent's tab world;
    # leave one cause row per agent (bounded: one row, ids only).
    record_global_mutation(past_actions_svc, _all_agent_ids(agent_mgr),
                           app_id="__list_apps__", action="registry_unregistered",
                           summary=f"App removed from registry via API ({app_id})",
                           extra={"type": "apps", "app_id": app_id},
                           time_svc=time_svc)
    return {"deleted": True}


@router.put("/apps/{app_id}", dependencies=[Depends(require_admin)])
async def update_app(
    app_id: str,
    payload: dict,
    app_registry: AppRegistry = Depends(_get_app_registry),
    agent_mgr: AgentManager = Depends(_get_agent_mgr),
    past_actions_svc=Depends(past_actions_svc_dep),
    time_svc=Depends(time_svc_dep),
    _: str = Depends(get_current_user),
):
    existing = app_registry.get_app(app_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="App not found")
    icon = payload.get("icon")
    if icon is not None and not validate_icon(icon):
        raise HTTPException(status_code=422, detail="Field 'icon' must be a single character or emoji (1-2 unicode code points)")
    record = app_registry.update_app(
        app_id=app_id,
        name=payload.get("name"),
        description=payload.get("description"),
        version=payload.get("version"),
        icon=icon,
        is_available=payload.get("is_available"),
        requires_confirmation=payload.get("requires_confirmation"),
        timeout_seconds=payload.get("timeout_seconds"),
    )
    # Issue #492: a global registry update (availability/flags) reshapes every
    # agent's world; leave one cause row per agent (bounded: ids only).
    record_global_mutation(past_actions_svc, _all_agent_ids(agent_mgr),
                           app_id="__list_apps__", action="registry_updated",
                           summary=f"App registry entry changed via API ({app_id})",
                           extra={"type": "apps", "app_id": app_id},
                           time_svc=time_svc)
    return vars(record)


@router.get("/agents/{agent_id}/apps")
async def list_agent_apps(
    agent_id: str,
    agent_app_mgr: AgentAppManager = Depends(_get_agent_app_mgr),
    _: str = Depends(get_current_user),
):
    apps = agent_app_mgr.list_agent_apps(agent_id)
    return [_redact_agent_app(a) for a in apps]


@router.get("/agents/{agent_id}/apps/enabled")
async def list_enabled_agent_apps(
    agent_id: str,
    agent_app_mgr: AgentAppManager = Depends(_get_agent_app_mgr),
    _: str = Depends(get_current_user),
):
    apps = agent_app_mgr.list_enabled_agent_apps(agent_id)
    return [_redact_agent_app(a) for a in apps]


@router.post("/agents/{agent_id}/apps")
async def install_app(
    agent_id: str,
    payload: dict,
    agent_app_mgr: AgentAppManager = Depends(_get_agent_app_mgr),
    app_registry: AppRegistry = Depends(_get_app_registry),
    past_actions_svc=Depends(past_actions_svc_dep),
    time_svc=Depends(time_svc_dep),
    _: str = Depends(get_current_user),
):
    app_id = payload.get("app_id")
    if not app_id:
        raise HTTPException(status_code=422, detail="Field 'app_id' is required")

    app = app_registry.get_app(app_id)
    if app is None:
        raise HTTPException(status_code=404, detail="App not found in registry")
    if not app.is_available:
        raise HTTPException(status_code=400, detail="App is not available")

    result = agent_app_mgr.install_app(
        agent_id=agent_id,
        app_id=app_id,
        config=payload.get("config"),
    )
    if result is None:
        raise HTTPException(
            status_code=409,
            detail=f"App '{app_id}' is already installed for agent '{agent_id}'",
        )
    # Issue #486: installing reshapes what the agent can do; leave a cause row.
    record_world_mutation(past_actions_svc, agent_id, app_id="__list_apps__",
                          action="installed",
                          summary=f"App installed via API ({app_id})",
                          extra={"type": "apps", "app_id": app_id},
                          time_svc=time_svc)
    return _redact_agent_app(result)


@router.get("/app-groups")
def list_app_groups(_: str = Depends(get_current_user)):
    return [
        {
            "id": g.id, "name": g.name, "description": g.description,
            "apps": [{"app_id": i, "description": d} for i, d in g.apps.items()],
        }
        for g in APP_GROUPS
    ]


@router.get("/app-sets")
def list_app_sets(_: str = Depends(get_current_user)):
    return [
        {"id": s.id, "name": s.name, "description": s.description, "app_ids": list(s.app_ids)}
        for s in APP_SETS
    ]


@router.post("/agents/{agent_id}/app-sets/{set_id}")
def install_set(
    agent_id: str,
    set_id: str,
    agent_app_mgr: AgentAppManager = Depends(_get_agent_app_mgr),
    app_registry: AppRegistry = Depends(_get_app_registry),
    past_actions_svc=Depends(past_actions_svc_dep),
    time_svc=Depends(time_svc_dep),
    _: str = Depends(get_current_user),
):
    """Add the apps of a set that the agent lacks. Apps it has stay as they are."""
    app_set = get_app_set(set_id)
    if app_set is None:
        raise HTTPException(status_code=404, detail="App set not found")
    result = install_app_set(app_set, agent_id, app_registry, agent_app_mgr)
    if result["installed"]:
        record_world_mutation(past_actions_svc, agent_id, app_id="__list_apps__",
                              action="installed",
                              summary=f"App set installed via API ({set_id}): "
                                      + ", ".join(result["installed"]),
                              extra={"type": "apps", "app_set": set_id,
                                     "count": len(result["installed"])},
                              time_svc=time_svc)
    return result


@router.get("/agents/{agent_id}/apps/{app_id}")
async def get_agent_app(
    agent_id: str,
    app_id: str,
    agent_app_mgr: AgentAppManager = Depends(_get_agent_app_mgr),
    _: str = Depends(get_current_user),
):
    record = agent_app_mgr.get_agent_app(agent_id, app_id)
    if record is None:
        raise HTTPException(status_code=404, detail="App installation not found")
    return _redact_agent_app(record)


@router.delete("/agents/{agent_id}/apps/{app_id}")
async def uninstall_app(
    agent_id: str,
    app_id: str,
    agent_app_mgr: AgentAppManager = Depends(_get_agent_app_mgr),
    past_actions_svc=Depends(past_actions_svc_dep),
    time_svc=Depends(time_svc_dep),
    _: str = Depends(get_current_user),
):
    result = agent_app_mgr.uninstall_app(agent_id, app_id)
    if not result:
        raise HTTPException(status_code=404, detail="App installation not found")
    record_world_mutation(past_actions_svc, agent_id, app_id="__list_apps__",
                          action="uninstalled",
                          summary=f"App uninstalled via API ({app_id})",
                          extra={"type": "apps", "app_id": app_id},
                          time_svc=time_svc)
    return {"deleted": True}


@router.put("/agents/{agent_id}/apps/{app_id}/enable")
async def enable_app(
    agent_id: str,
    app_id: str,
    agent_app_mgr: AgentAppManager = Depends(_get_agent_app_mgr),
    past_actions_svc=Depends(past_actions_svc_dep),
    time_svc=Depends(time_svc_dep),
    _: str = Depends(get_current_user),
):
    record = agent_app_mgr.enable_app(agent_id, app_id)
    if record is None:
        raise HTTPException(status_code=404, detail="App installation not found")
    record_world_mutation(past_actions_svc, agent_id, app_id="__list_apps__",
                          action="enabled",
                          summary=f"App enabled via API ({app_id})",
                          extra={"type": "apps", "app_id": app_id},
                          time_svc=time_svc)
    return _redact_agent_app(record)


@router.put("/agents/{agent_id}/apps/{app_id}/disable")
async def disable_app(
    agent_id: str,
    app_id: str,
    agent_app_mgr: AgentAppManager = Depends(_get_agent_app_mgr),
    past_actions_svc=Depends(past_actions_svc_dep),
    time_svc=Depends(time_svc_dep),
    _: str = Depends(get_current_user),
):
    record = agent_app_mgr.disable_app(agent_id, app_id)
    if record is None:
        raise HTTPException(status_code=404, detail="App installation not found")
    record_world_mutation(past_actions_svc, agent_id, app_id="__list_apps__",
                          action="disabled",
                          summary=f"App disabled via API ({app_id})",
                          extra={"type": "apps", "app_id": app_id},
                          time_svc=time_svc)
    return _redact_agent_app(record)


@router.put("/agents/{agent_id}/apps/{app_id}/config")
async def set_app_config(
    agent_id: str,
    app_id: str,
    payload: dict,
    agent_app_mgr: AgentAppManager = Depends(_get_agent_app_mgr),
    past_actions_svc=Depends(past_actions_svc_dep),
    time_svc=Depends(time_svc_dep),
    _: str = Depends(get_current_user),
):
    import json
    config = payload.get("config")
    config_json = json.dumps(config) if config is not None and not isinstance(config, str) else config
    record = agent_app_mgr.set_app_config(agent_id, app_id, config_json)
    if record is None:
        raise HTTPException(status_code=404, detail="App installation not found")
    # Issue #486: config shapes every later execute; record the transition,
    # never the config body itself.
    record_world_mutation(past_actions_svc, agent_id, app_id="__list_apps__",
                          action="config_set",
                          summary=f"App config changed via API ({app_id})",
                          extra={"type": "apps", "app_id": app_id},
                          time_svc=time_svc)
    return _redact_agent_app(record)


@router.patch("/tabs/{tab_id}/persist")
async def toggle_tab_persistence(
    tab_id: str,
    payload: dict,
    app_tab_mgr = Depends(_get_app_tab_mgr),
    past_actions_svc=Depends(past_actions_svc_dep),
    time_svc=Depends(time_svc_dep),
    _: str = Depends(get_current_user),
):
    def update_persistence():
        record = app_tab_mgr.get_open_app(tab_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Tab not found")
        persistent = payload.get("persistent", True)
        app_tab_mgr.set_tab_persistence(tab_id, bool(persistent), agent_id=record.agent_id)
        app_tab_mgr.refresh_interface(tab_id, agent_id=record.agent_id)
        # Issue #332: flipping persistence reshapes the tab world (closable,
        # durable, affordances); leave a cause row in the owning agent's stream.
        record_world_mutation(past_actions_svc, record.agent_id, app_id=record.app_id,
                              action="persistence_set",
                              summary=f"Tab persistence set to {bool(persistent)} via API ({tab_id})",
                              extra={"type": "tabs", "tab_id": tab_id,
                                     "is_persistent": bool(persistent)},
                              time_svc=time_svc)
        return {"tab_id": tab_id, "is_persistent": bool(persistent)}

    return await run_in_threadpool(update_persistence)


@router.get("/tabs")
async def list_tabs(
    request: Request,
    _: str = Depends(get_current_user),
):
    app_tab_mgr = _get_app_tab_mgr(request)
    return {"message": "Specify an agent_id query parameter to list tabs"}


@router.get("/agents/{agent_id}/tabs")
async def list_agent_tabs(
    agent_id: str,
    app_tab_mgr = Depends(_get_app_tab_mgr),
    _: str = Depends(get_current_user),
):
    tabs = await run_in_threadpool(app_tab_mgr.list_open_apps, agent_id)
    return [
        {
            "tab_id": t.id,
            "app_id": t.app_id,
            "tab_label": t.tab_label,
            "is_persistent": t.is_persistent,
        }
        for t in tabs
    ]
