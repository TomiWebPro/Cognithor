"""Runner <-> simulator parity: shortcut-key objects with *scalar* values.

``normalize_item`` (core/agent/command_input.py:127-141) has a branch that maps
a scalar shortcut value onto its property (``open_app -> app_id``,
``close_tab -> tab_id``, lines 135-136). Every sibling shortcut smoke drives
those keys with a dict value; the scalar form was never observed on either
dispatch path. A human rehearsing ``{"open_app": "list_directory"}`` in the
simulator must change the same tab state as a production turn, so this file
drives scalar shortcuts, a falsy scalar shortcut (the missing-time branch), and
a nested shortcut (the single-pass invariant, issue #241) on both ``_dispatch``
and ``AgentRunner._handle_commands_in_order``.

Observations are state we set — owned tab ids, stored alarm counts and assistant
outcome shapes (error vs success) — never rendered wording.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, install_app, make_services, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler

APP = "list_directory"
FUTURE = "20990101"  # coerced by both paths to 2099-01-01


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


def _runner(services: dict) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=None,  # command handling never calls the LLM
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _drive(services: dict, aid: str, path: str, payload: dict) -> None:
    if path == "sim":
        dispatch(services, aid, payload)
    else:
        agent = services["agent_mgr"].get_agent(aid)
        _runner(services)._handle_commands_in_order(json.dumps(payload), agent, aid)


def _owned_tab_ids(services: dict, aid: str) -> list[str]:
    """Ids of the agent's non-persistent (owned) tabs."""
    return sorted(t.id for t in services["app_tab_mgr"].list_open_apps(aid)
                  if not t.is_persistent)


def _owned_app_ids(services: dict, aid: str) -> list[str]:
    return sorted(t.app_id for t in services["app_tab_mgr"].list_open_apps(aid)
                  if not t.is_persistent)


def _alarm_count(services: dict, aid: str) -> int:
    return len(services["alarm_svc"].list_alarms(aid))


def _assistant_shapes(services: dict, aid: str) -> list[str]:
    """Error vs success, never the message itself."""
    shapes = []
    for row in services["past_actions_svc"].get_recent_actions(aid, 50):
        if row.role != "assistant":
            continue
        try:
            payload = json.loads(row.content)
        except (TypeError, ValueError):
            shapes.append("other")
            continue
        if isinstance(payload, dict) and "error" in payload:
            shapes.append("error")
        elif isinstance(payload, dict) and payload.get("success") is True:
            shapes.append("success")
        else:
            shapes.append("other")
    return shapes


@pytest.mark.parametrize("path", ["sim", "run"])
def test_scalar_open_app_opens_one_owned_tab(path: str) -> None:
    """``{"open_app": APP}`` opens exactly the same owned tab on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            aid = services["agent_mgr"].create_agent(
                name=f"scalar-open-{path}").agent_id
            install_app(services, aid, APP)
            _drive(services, aid, path, {"open_app": APP})
            assert _owned_app_ids(services, aid) == [APP]
            assert len(_owned_tab_ids(services, aid)) == 1
        finally:
            stop_services(services)


@pytest.mark.parametrize("path", ["sim", "run"])
def test_scalar_close_tab_closes_the_same_tab(path: str) -> None:
    """``{"close_tab": <id>}`` (scalar) removes the owned tab on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            aid = services["agent_mgr"].create_agent(
                name=f"scalar-close-{path}").agent_id
            install_app(services, aid, APP)
            tab_id, _ = services["app_tab_mgr"].open_app(aid, APP, params={})
            assert _owned_tab_ids(services, aid) == [tab_id]

            _drive(services, aid, path, {"close_tab": tab_id})
            assert _owned_tab_ids(services, aid) == []
        finally:
            stop_services(services)


@pytest.mark.parametrize("value", ["", None])
def test_falsy_set_alarm_shortcut_records_the_same_missing_time_outcome(value) -> None:
    """A falsy scalar ``set_alarm`` shortcut takes the missing-time branch.

    ``set_alarm`` has no value property, so a falsy scalar normalizes to a bare
    ``{"command": "set_alarm"}``. Both paths must store no alarm and record the
    same assistant error outcome (the missing-time past action).
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"falsy-alarm-{path}").agent_id
                _drive(services, aid, path, {"set_alarm": value})
                observed[path] = (_alarm_count(services, aid),
                                  _assistant_shapes(services, aid))
            assert observed["sim"] == observed["run"] == (0, ["error"])
        finally:
            stop_services(services)


def test_nested_shortcut_is_normalized_once_on_both_paths() -> None:
    """A shortcut key nested inside another shortcut's value stays dormant.

    Issue #241 guards against a second normalization pass: after the outer
    ``open_app`` is rewritten, a naive second pass would rewrite the dormant
    ``set_alarm`` key into a real alarm command. Both paths must open one tab
    and store zero alarms.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"nested-shortcut-{path}").agent_id
                install_app(services, aid, APP)
                _drive(services, aid, path, {
                    "open_app": {"app_id": APP, "set_alarm": {"time": FUTURE}},
                })
                observed[path] = (_owned_app_ids(services, aid),
                                  _alarm_count(services, aid))
            assert observed["sim"] == observed["run"] == ([APP], 0)
        finally:
            stop_services(services)
