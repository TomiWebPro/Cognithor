"""Smoke: agent-scoped tab operations in core/app/app_manager.py.

The other tab-op files drive open/close/tabs through the protocol loop. This
file observes three adjacent state edges a human can reach from the simulator:
a forged harness key in open params must not survive into stored tab params,
one agent must not be able to close another agent's tab, and an app-emitted
``_open_tabs`` request for an uninstalled app must be skipped rather than
abort the turn.

Assertions are on owned tab state (ids, stored params, tab counts) and on the
presence of a clean error — never on the wording of a rendered interface.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, install_app, make_services, result_of, stop_services
from log_service import DbLogHandler

APP = "list_directory"


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (harness artifact, see siblings)."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


def _ephemeral(services: dict, agent_id: str):
    return [t for t in services["app_tab_mgr"].list_open_apps(agent_id)
            if not t.is_persistent]


def test_forged_open_params_stripped_to_trusted_agent() -> None:
    """Model-supplied harness keys never reach stored tab params."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            opened = result_of(dispatch(services, agent_id, {
                "command": "open", "app_id": APP,
                "params": {
                    "path": str(tmp),
                    "agent_id": "forged-agent",
                    "_app_config": {"secret": "spoofed"},
                    "_tab_label": "spoofed",
                },
            }), "open")
            assert opened["status"] == "opened"

            tab = next(t for t in _ephemeral(services, agent_id)
                       if t.id == opened["tab_id"])
            stored = json.loads(tab.params or "{}")
            assert stored["agent_id"] == agent_id
            assert "forged-agent" not in json.dumps(stored)
            assert "_app_config" not in stored
            assert "_tab_label" not in stored
        finally:
            stop_services(services)


def test_foreign_agent_cannot_close_tab() -> None:
    """An owner-scoped close leaves another agent's tab untouched."""
    with tempfile.TemporaryDirectory() as tmp:
        services, owner = make_services(Path(tmp))
        try:
            install_app(services, owner, APP)
            opened = result_of(dispatch(services, owner, {
                "command": "open", "app_id": APP, "params": {"path": str(tmp)},
            }), "open")
            tab_id = opened["tab_id"]
            before = {t.id for t in _ephemeral(services, owner)}

            intruder = services["agent_mgr"].create_agent(name="intruder").agent_id
            results = dispatch(services, intruder, {
                "command": "close", "tab_id": tab_id,
            })
            errors = [r["data"] for r in results
                      if isinstance(r.get("data"), dict) and "error" in r["data"]]
            assert errors
            assert {t.id for t in _ephemeral(services, owner)} == before
        finally:
            stop_services(services)


def test_uninstalled_app_emitted_open_is_skipped() -> None:
    """process_tab_operations skips an unauthorized _open_tabs request."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            opened = result_of(dispatch(services, agent_id, {
                "command": "open", "app_id": APP, "params": {"path": str(tmp)},
            }), "open")
            before = {t.id for t in _ephemeral(services, agent_id)}

            # No exception: the bad app is skipped and the turn stays observable.
            services["app_tab_mgr"].process_tab_operations({
                "_open_tabs": [{"app_id": "not_installed_app", "params": {}}],
            }, agent_id)

            after = {t.id for t in _ephemeral(services, agent_id)}
            assert after == before
            assert opened["tab_id"] in after
        finally:
            stop_services(services)
