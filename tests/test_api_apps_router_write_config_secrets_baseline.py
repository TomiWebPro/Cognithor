"""enable/disable/set_config write routes echo raw app config — live bearer tokens leak past the #252 redaction sweep (#255).

The three per-agent app **write** routes serialize the full database record with
``vars()`` (``api_service/routers/apps_router.py:241,254,271``).  ``enable_app``
and ``disable_app`` only toggle ``is_enabled`` yet still return the stored
config, so a caller never needs a GET to read it; ``set_app_config`` stores the
supplied config verbatim and echoes it straight back.  ``http_api``'s
``headers`` and ``notify``'s ``api_key`` are documented secret-bearing configs.

The routes bind ``get_current_user`` to ``_`` and do no ownership check (open
#214), so any JWT holder can call ``PUT /agents/<victim>/apps/http_api/enable``
and read the victim's live bearer token from the response.  #252 scopes its fix
to the four GET/install echo sites only; this file pins the three write sites
that leak the same secrets if that fix lands unextended.

COORDINATION.md:23 forbids api_service edits for builders, so this file only
*observes* the shipped routes with recording stubs — no DB and no network.
Observation smokes only: structural facts (``vars()``, JWT discarded, no shared
redactor) plus functional calls whose sentinel flows through unchanged.  Pinned
as a KNOWN BASELINE so a seven-site redaction fix flips these; controls keep the
observation anchored to the real routes' benign fields and verbatim storage.
"""

from __future__ import annotations

import asyncio
import inspect
import json

from fastapi.params import Depends as DependsParam

from api_service.auth import get_current_user
from api_service.routers import apps_router
from api_service.routers.apps_router import disable_app, enable_app, set_app_config
from apps_service.models import AgentAppRecord

ATTACKER = "attacker-jwt-holder"
AGENT = "victim-agent"
APP_ID = "notify"
HTTP_TOKEN = "Bearer SENTINEL-WRITE-HTTP-TOKEN"
NOTIFY_TOKEN = "SENTINEL-WRITE-NOTIFY-KEY"
CONFIG = {"headers": {"Authorization": HTTP_TOKEN}, "api_key": NOTIFY_TOKEN}
RAW_CONFIG = json.dumps(CONFIG)

WRITE_ROUTES = (enable_app, disable_app, set_app_config)


class _WriteAppMgr:
    """Recording stand-in for AgentAppManager — returns the victim record."""

    def __init__(self, record: AgentAppRecord) -> None:
        self.record = record
        self.calls: list[tuple] = []

    def enable_app(self, agent_id: str, app_id: str):
        self.calls.append(("enable", agent_id, app_id))
        return self.record

    def disable_app(self, agent_id: str, app_id: str):
        self.calls.append(("disable", agent_id, app_id))
        return self.record

    def set_app_config(self, agent_id: str, app_id: str, config_json: str):
        self.calls.append(("config", agent_id, app_id, config_json))
        self.record.config = config_json
        return self.record


def _record() -> AgentAppRecord:
    return AgentAppRecord(agent_id=AGENT, app_id=APP_ID, config=RAW_CONFIG)


def _write_outputs(mgr: _WriteAppMgr) -> list[dict]:
    """Call the three real write routes as an attacker identity."""
    return [
        asyncio.run(enable_app(AGENT, APP_ID, mgr, ATTACKER)),
        asyncio.run(disable_app(AGENT, APP_ID, mgr, ATTACKER)),
        asyncio.run(set_app_config(AGENT, APP_ID, {"config": CONFIG}, mgr, ATTACKER)),
    ]


def test_shared_agent_app_redactor_covers_writes() -> None:
    """REGRESSION (#255): the shared helper redacts all three write echoes."""
    assert hasattr(apps_router, "_redact_agent_app")
    for fn in WRITE_ROUTES:
        assert "_redact_agent_app" in inspect.getsource(fn)


def test_write_routes_discard_the_jwt_identity() -> None:
    """KNOWN BASELINE (#255): every write route binds the caller to `_`."""
    for fn in WRITE_ROUTES:
        params = inspect.signature(fn).parameters
        assert "_" in params
        assert isinstance(params["_"].default, DependsParam)
        assert params["_"].default.dependency is get_current_user
        assert "current_user" not in params


def test_no_live_tokens_in_any_write_route_response() -> None:
    """REGRESSION (#255): config redacted — neither sentinel — on all three echoes."""
    mgr = _WriteAppMgr(_record())
    for out in _write_outputs(mgr):
        assert out["config"] == "[redacted]"
        assert HTTP_TOKEN not in str(out)
        assert NOTIFY_TOKEN not in str(out)


def test_control_config_is_stored_verbatim_and_fields_survive() -> None:
    """Control (#255): storage is verbatim and benign fields still returned."""
    mgr = _WriteAppMgr(_record())
    outs = _write_outputs(mgr)
    assert mgr.calls[-1] == ("config", AGENT, APP_ID, RAW_CONFIG)
    assert mgr.record.config == RAW_CONFIG
    for out in outs:
        assert out["agent_id"] == AGENT
        assert out["app_id"] == APP_ID
