"""Shared helpers for app + simulator-protocol tests.

Import-safe (no side effects at import). Every per-app test
(tests/test_apps_<app_id>.py) builds on these so all apps are held to the
same human-simulation contract.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CONFIG_TYPES = {"string", "password", "integer", "boolean"}


def load_manifest(app_id: str) -> dict:
    path = ROOT / "apps" / app_id / "manifest.py"
    assert path.exists(), f"missing apps/{app_id}/manifest.py"
    spec = importlib.util.spec_from_file_location(f"{app_id}.manifest", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert isinstance(module.MANIFEST, dict), "MANIFEST must be a dict"
    return module.MANIFEST


def load_handler_class(app_id: str):
    from core.app.app_manager import AppHandler

    path = ROOT / "apps" / app_id / "handler.py"
    assert path.exists(), f"missing apps/{app_id}/handler.py"
    spec = importlib.util.spec_from_file_location(f"{app_id}.handler", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for name in dir(module):
        obj = getattr(module, name)
        if isinstance(obj, type) and issubclass(obj, AppHandler) and obj is not AppHandler:
            return obj
    raise AssertionError(f"no AppHandler subclass in apps/{app_id}/handler.py")


def check_manifest(app_id: str) -> list[str]:
    """Return a list of violations (empty = valid manifest)."""
    errors: list[str] = []
    try:
        m = load_manifest(app_id)
    except (AssertionError, Exception) as e:
        return [str(e)]
    if m.get("app_id") != app_id:
        errors.append(f"app_id {m.get('app_id')!r} must match directory {app_id!r}")
    if not m.get("name"):
        errors.append("name is required")
    icon = m.get("icon", "")
    if not (1 <= len(icon) <= 2):
        errors.append(f"icon must be 1-2 code points, got {icon!r}")
    for section in ("parameters", "outputs"):
        params = m.get(section, [])
        if not isinstance(params, list):
            errors.append(f"{section} must be a list")
            continue
        for p in params:
            for key in ("name", "type", "description"):
                if key not in p:
                    errors.append(f"{section} entry missing {key!r}: {p}")
            if "required" in p and not isinstance(p["required"], bool):
                errors.append(f"{section} entry 'required' must be bool: {p}")
    for c in m.get("config_schema", []):
        for key in ("name", "type", "label"):
            if key not in c:
                errors.append(f"config_schema entry missing {key!r}: {c}")
        if c.get("type") not in CONFIG_TYPES:
            errors.append(f"config_schema unknown type {c.get('type')!r} (want one of {sorted(CONFIG_TYPES)})")
    return errors


def make_services(tmp_dir: Path) -> tuple[dict, str]:
    """Init full service stack on temp DBs + create + return (services, agent_id)."""
    from sim_agent_service.simulator import _init_services

    tmp_dir.mkdir(parents=True, exist_ok=True)
    services = _init_services(
        use_encryption=False,
        db_path=tmp_dir / "cognithor.db",
        apps_dir=ROOT / "apps",
        log_db_path=tmp_dir / "cognithor_logs.db",
    )
    agent = services["agent_mgr"].create_agent(name="test-agent")
    # Issue #449: the FS jail is workspace-only by default. Remember the
    # test workspace so install_app() can declare it explicitly — the same
    # deliberate widening a production operator performs.
    services["_tmp_root"] = str(tmp_dir)
    return services, agent.agent_id


def stop_services(services: dict) -> None:
    try:
        services["alarm_scheduler"].stop()
    except Exception:
        pass


def install_app(services: dict, agent_id: str, app_id: str, config: dict | None = None) -> None:
    """Install + enable an app, optionally seeding per-agent config JSON.

    Issue #449: the FS jail is workspace-only by default, so smoke tests that
    operate on a temp dir pass ``{"fs_allow_roots": [str(tmp)]}`` explicitly —
    the same deliberate widening a production operator performs.
    """
    import json as _json

    mgr = services["agent_app_mgr"]
    if config is None and services.get("_tmp_root"):
        # Default the test workspace as this install's explicit roots.
        config = {"fs_allow_roots": [services["_tmp_root"]]}
    cfg = _json.dumps(config) if config is not None else None
    assert mgr.install_app(agent_id=agent_id, app_id=app_id, config=cfg) is not None, f"install {app_id} failed"
    assert mgr.enable_app(agent_id, app_id) is not None, f"enable {app_id} failed"


def dispatch(services: dict, agent_id: str, payload: Any) -> list[dict]:
    import json

    from sim_agent_service.simulator import _dispatch

    raw = payload if isinstance(payload, str) else json.dumps(payload)
    agent = services["agent_mgr"].get_agent(agent_id)
    return _dispatch(raw, services, agent_id, agent=agent)


def result_of(results: list[dict], command: str) -> dict:
    for r in results:
        if r.get("command") == command and r.get("type") == "result":
            return r["data"]
    raise AssertionError(f"no result for command {command!r} in {results}")
