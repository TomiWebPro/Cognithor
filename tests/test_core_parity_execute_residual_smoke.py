"""Runner <-> simulator parity: residual execute-path branches.

Coverage shows four guarded branches on the ``execute`` path that neither
dispatch family reaches: a corrupt stored app config, a handler exception with
a long message, a handler whose ``get_action_summary`` raises, and a past-action
payload that cannot be JSON-encoded. Both paths implement each guard; this
smoke drives one deliberately odd handler through ``_dispatch`` and through
``AgentRunner`` and compares what each path actually observed.

Observations are bounded state we supplied — result shape, error length, the
config the handler saw and whether either path crashed — never rendered wording.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, install_app, make_services, result_of, stop_services
from core.app.app_manager import AppHandler
from core.agent.runner import AgentRunner
from log_service import DbLogHandler

APP = "list_directory"
LONG_ERROR = "E" * 600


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


class _EchoConfig(AppHandler):
    def execute(self, params: dict) -> dict:
        return {"success": True, "app_id": APP,
                "seen": params.get("_app_config", "<absent>")}


class _RaisingHandler(AppHandler):
    def execute(self, params: dict) -> dict:
        raise RuntimeError(LONG_ERROR)


class _BadSummaryHandler(AppHandler):
    def execute(self, params: dict) -> dict:
        return {"success": True, "app_id": APP, "marker": "summary-bug"}

    def get_action_summary(self, params: dict, result: dict):
        raise RuntimeError("broken summary hook")


class _UnencodableResult(AppHandler):
    def execute(self, params: dict) -> dict:
        # A set in a whitelisted outcome field defeats compact_for_past_action's
        # json.dumps, exercising the fallback wrapper on both dispatch paths.
        return {"success": True, "app_id": {1, 2}}


def _runner(services: dict) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=None,
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _drive(services: dict, aid: str, path: str) -> dict:
    """Execute APP on one path and return its bounded execute result data."""
    payload = {"command": "execute", "app_id": APP, "action": {"path": "/tmp"}}
    if path == "sim":
        return result_of(dispatch(services, aid, payload), "execute")
    agent = services["agent_mgr"].get_agent(aid)
    _, _, visible, _ = _runner(services)._handle_commands_in_order(
        json.dumps(payload), agent, aid)
    for r in visible:
        # The runner labels an error payload "error" where the simulator labels
        # the same bounded payload "execute" (issue #239); compare the data,
        # never the channel label.
        if r.get("command") in ("execute", "error"):
            return r["data"]
    raise AssertionError(f"no execute outcome in {visible}")


def _observed(handler: AppHandler, *, config: str | None = None) -> tuple:
    """Drive both paths from fresh agents and return (sim, run, crashed)."""
    results = {}
    crashed = {}
    for path in ("sim", "run"):
        with tempfile.TemporaryDirectory() as tmp:
            root = logging.getLogger()
            saved_handlers = root.handlers[:]
            svc, aid = make_services(Path(tmp))
            try:
                install_app(svc, aid, APP)
                if config is not None:
                    svc["agent_app_mgr"].set_app_config(aid, APP, config)
                svc["app_tab_mgr"].register_handler(APP, handler)
                results[path] = _drive(svc, aid, path)
                crashed[path] = None
            except Exception as exc:
                results[path], crashed[path] = None, type(exc).__name__
            finally:
                stop_services(svc)
                # Detach this service's DbLogHandler before its temp DB is gone.
                root.handlers = saved_handlers
    return results["sim"], results["run"], (crashed["sim"], crashed["run"])


def test_corrupt_app_config_is_ignored_on_both_paths() -> None:
    """A non-JSON config leaves no injected _app_config on either path."""
    sim, run, crashed = _observed(_EchoConfig(), config="{not-json")
    assert crashed == (None, None)
    assert sim == run
    assert sim["seen"] == "<absent>"
    assert sim["success"] is True


def test_valid_app_config_is_injected_on_both_paths() -> None:
    """Control: a valid config reaches the handler identically on both paths."""
    sim, run, crashed = _observed(_EchoConfig(), config='{"k": "v"}')
    assert crashed == (None, None)
    assert sim == run
    assert sim["seen"] == {"k": "v"}


def test_long_handler_exception_is_bounded_on_both_paths() -> None:
    """A 600-char exception yields the same bounded error on both paths."""
    sim, run, crashed = _observed(_RaisingHandler())
    assert crashed == (None, None)
    assert sim == run
    assert sim["success"] is False
    assert sim["app_id"] == APP
    # The 600-char exception is bounded before it reaches either path, not
    # asserted by wording. (The runner prefixes its own short label.)
    assert len(sim["error"]) < len(LONG_ERROR)


def test_bad_summary_hook_does_not_abort_either_path() -> None:
    """A raising get_action_summary hook leaves the same execute result."""
    sim, run, crashed = _observed(_BadSummaryHandler())
    assert crashed == (None, None)
    assert sim == run
    assert sim["success"] is True
    assert sim["marker"] == "summary-bug"


def test_unencodable_past_payload_does_not_abort_either_path() -> None:
    """A non-JSON-safe result still executes and returns the same data."""
    sim, run, crashed = _observed(_UnencodableResult())
    assert crashed == (None, None)
    assert sim == run
    assert sim["success"] is True
