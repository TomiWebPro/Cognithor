from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, Request

from apps_service import AppRegistry, AgentAppManager, validate_icon

from ..auth import get_current_user, require_agent_scope

router = APIRouter(tags=["apps"], dependencies=[Depends(require_agent_scope)])


def _get_app_registry(request: Request) -> AppRegistry:
    return request.app.state.app_registry


def _get_agent_app_mgr(request: Request) -> AgentAppManager:
    return request.app.state.agent_app_mgr


def _get_app_tab_mgr(request: Request):
    return request.app.state.app_tab_mgr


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
async def get_app_config_schema(
    app_id: str,
    app_registry: AppRegistry = Depends(_get_app_registry),
    _: str = Depends(get_current_user),
):
    record = app_registry.get_app(app_id)
    if record is None:
        raise HTTPException(status_code=404, detail="App not found")
    schema = []
    if record.manifest:
        try:
            manifest = json.loads(record.manifest) if isinstance(record.manifest, str) else record.manifest
            schema = manifest.get("config_schema", [])
        except (json.JSONDecodeError, TypeError):
            pass
    return {"app_id": app_id, "config_schema": schema}


@router.post("/apps")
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
    if manifest.icon and not validate_icon(manifest.icon):
        raise HTTPException(status_code=422, detail="Field 'icon' must be a single character or emoji (1-2 unicode code points)")
    record = app_registry.register_app(
        manifest,
        directory=payload.get("directory"),
    )
    return vars(record)


@router.delete("/apps/{app_id}")
async def unregister_app(
    app_id: str,
    app_registry: AppRegistry = Depends(_get_app_registry),
    _: str = Depends(get_current_user),
):
    existing = app_registry.get_app(app_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="App not found")
    app_registry.unregister_app(app_id)
    return {"deleted": True}


@router.put("/apps/{app_id}")
async def update_app(
    app_id: str,
    payload: dict,
    app_registry: AppRegistry = Depends(_get_app_registry),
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
    return _redact_agent_app(result)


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
    _: str = Depends(get_current_user),
):
    result = agent_app_mgr.uninstall_app(agent_id, app_id)
    if not result:
        raise HTTPException(status_code=404, detail="App installation not found")
    return {"deleted": True}


@router.put("/agents/{agent_id}/apps/{app_id}/enable")
async def enable_app(
    agent_id: str,
    app_id: str,
    agent_app_mgr: AgentAppManager = Depends(_get_agent_app_mgr),
    _: str = Depends(get_current_user),
):
    record = agent_app_mgr.enable_app(agent_id, app_id)
    if record is None:
        raise HTTPException(status_code=404, detail="App installation not found")
    return _redact_agent_app(record)


@router.put("/agents/{agent_id}/apps/{app_id}/disable")
async def disable_app(
    agent_id: str,
    app_id: str,
    agent_app_mgr: AgentAppManager = Depends(_get_agent_app_mgr),
    _: str = Depends(get_current_user),
):
    record = agent_app_mgr.disable_app(agent_id, app_id)
    if record is None:
        raise HTTPException(status_code=404, detail="App installation not found")
    return _redact_agent_app(record)


@router.put("/agents/{agent_id}/apps/{app_id}/config")
async def set_app_config(
    agent_id: str,
    app_id: str,
    payload: dict,
    agent_app_mgr: AgentAppManager = Depends(_get_agent_app_mgr),
    _: str = Depends(get_current_user),
):
    import json
    config = payload.get("config")
    config_json = json.dumps(config) if config is not None and not isinstance(config, str) else config
    record = agent_app_mgr.set_app_config(agent_id, app_id, config_json)
    if record is None:
        raise HTTPException(status_code=404, detail="App installation not found")
    return _redact_agent_app(record)


@router.patch("/tabs/{tab_id}/persist")
async def toggle_tab_persistence(
    tab_id: str,
    payload: dict,
    app_tab_mgr = Depends(_get_app_tab_mgr),
    _: str = Depends(get_current_user),
):
    record = app_tab_mgr.get_open_app(tab_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Tab not found")
    persistent = payload.get("persistent", True)
    app_tab_mgr.set_tab_persistence(tab_id, bool(persistent), agent_id=record.agent_id)
    app_tab_mgr.refresh_interface(tab_id, agent_id=record.agent_id)
    return {"tab_id": tab_id, "is_persistent": bool(persistent)}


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
    tabs = app_tab_mgr.list_open_apps(agent_id)
    return [
        {
            "tab_id": t.id,
            "app_id": t.app_id,
            "tab_label": t.tab_label,
            "is_persistent": t.is_persistent,
        }
        for t in tabs
    ]
