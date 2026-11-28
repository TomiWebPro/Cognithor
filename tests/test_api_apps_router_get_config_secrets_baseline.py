"""GET /agents/{id}/apps* returns raw app config — live bearer tokens to any JWT holder (#252).

Every per-agent app **GET/install** route serializes the full database record
with ``vars()`` (``api_service/routers/apps_router.py:161,171,202,215``), and
``AgentAppRecord.config`` (``apps_service/models.py:51-58``) is the unredacted
JSON string of the app's config.  ``http_api``'s ``headers`` and ``notify``'s
``api_key`` are documented secret-bearing configs, stored verbatim by
``set_app_config``.  All four routes bind ``get_current_user`` to ``_`` and do
no ownership check, so any holder of a valid JWT reads the live credentials.

This is a distinct gap from #153 (global settings keys) and #209 (provider
templates): neither redacts ``agent_apps.config``.  COORDINATION.md:23 forbids
api_service edits for builders, so this file only *observes* the shipped routes
— it imports them and calls them with recording stubs, no DB and no network.

Observation smokes only: structural facts (use of ``vars()``, JWT discarded,
no redaction helper) plus functional calls whose sentinel credential flows
through unchanged.  Pinned as a KNOWN BASELINE so adding a shared redaction
helper flips these assertions; a control keeps the observation anchored to the
real route's benign fields.
"""

from __future__ import annotations

import asyncio
import inspect
import json

from fastapi.params import Depends as DependsParam

from api_service.auth import get_current_user
from api_service.routers import apps_router
from api_service.routers.apps_router import (
    get_agent_app,
    install_app,
    list_agent_apps,
    list_enabled_agent_apps,
)
from apps_service.models import AgentAppRecord

ATTACKER = "attacker-jwt-holder"
AGENT = "victim-agent"
APP_ID = "http_api"
HTTP_TOKEN = "Bearer SENTINEL-HTTP-API-TOKEN"
NOTIFY_TOKEN = "SENTINEL-NOTIFY-API-KEY"
BENIGN = "visible-setting"
RAW_CONFIG = json.dumps(
    {
        "headers": {"Authorization": HTTP_TOKEN},
        "api_key": NOTIFY_TOKEN,
        "benign": BENIGN,
    }
)

GET_ROUTES = (list_agent_apps, list_enabled_agent_apps, install_app, get_agent_app)


class _AppMgr:
    """Recording stand-in for AgentAppManager — returns the victim record."""

    def __init__(self, record: AgentAppRecord) -> None:
        self.record = record
        self.installed: dict = {}

    def list_agent_apps(self, agent_id: str):
        return [self.record]

    def list_enabled_agent_apps(self, agent_id: str):
        return [self.record]

    def get_agent_app(self, agent_id: str, app_id: str):
        return self.record

    def install_app(self, agent_id: str, app_id: str, config=None):
        self.installed = {"agent_id": agent_id, "app_id": app_id, "config": config}
        return self.record


class _RegistryApp:
    app_id = APP_ID
    is_available = True


class _Registry:
    def get_app(self, app_id: str):
        return _RegistryApp()


def _get_outputs() -> list[dict]:
    """Call the four real GET/install routes as an attacker identity."""
    record = AgentAppRecord(agent_id=AGENT, app_id=APP_ID, config=RAW_CONFIG)
    mgr = _AppMgr(record)
    registry = _Registry()
    return [
        asyncio.run(list_agent_apps(AGENT, mgr, ATTACKER))[0],
        asyncio.run(list_enabled_agent_apps(AGENT, mgr, ATTACKER))[0],
        asyncio.run(
            install_app(
                AGENT,
                {"app_id": APP_ID, "config": RAW_CONFIG},
                mgr,
                registry,
                ATTACKER,
            )
        ),
        asyncio.run(get_agent_app(AGENT, APP_ID, mgr, ATTACKER)),
    ]


def test_no_agent_app_redaction_helper_exists_yet() -> None:
    """KNOWN BASELINE (#252): no shared redactor; all four routes use vars()."""
    assert not hasattr(apps_router, "_redact_agent_app")
    for fn in GET_ROUTES:
        assert "vars(" in inspect.getsource(fn)


def test_get_routes_discard_the_jwt_identity() -> None:
    """KNOWN BASELINE (#252): every route binds the caller to `_`."""
    for fn in GET_ROUTES:
        params = inspect.signature(fn).parameters
        assert "_" in params
        assert isinstance(params["_"].default, DependsParam)
        assert params["_"].default.dependency is get_current_user
        assert "current_user" not in params


def test_any_jwt_holder_reads_live_tokens_from_all_get_routes() -> None:
    """KNOWN BASELINE (#252): raw config — both sentinels — on all four echoes."""
    for out in _get_outputs():
        assert out["config"] == RAW_CONFIG
        assert HTTP_TOKEN in out["config"]
        assert NOTIFY_TOKEN in out["config"]


def test_control_benign_record_fields_still_returned() -> None:
    """Control (#252): the observation stays anchored to the real routes."""
    for out in _get_outputs():
        assert out["agent_id"] == AGENT
        assert out["app_id"] == APP_ID
        assert out["is_enabled"] is True
