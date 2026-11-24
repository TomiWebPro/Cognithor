"""core/context window build through the simulator's plain-input path.

The context-window smokes in sibling files either call
``AppTabManager.get_agent_context`` directly or drive the ``context`` command.
Neither drives the path a human actually uses to speak to the agent — plain text
or ``{"input": "..."}`` — which is handled by ``_dispatch`` -> ``_handle_input``.
That path resolves the agent's visibility flags through the shared
``_context_kwargs_from_agent`` helper and reports which system tabs it hid
(issue #096). Per agent.md a human must see what the agent sees, so this file
observes that the input path and the context-command path project the same
system-tab world.

Assertions are on state the agent owns (persistent system-tab rows and the
reported hidden-tab ids), never on rendered wording.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, stop_services
from log_service import DbLogHandler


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


def _input_view(services: dict, agent_id: str, text: str = "hello") -> dict:
    """Drive the plain-input path and return its observation (no wording checks)."""
    results = dispatch(services, agent_id, {"input": text})
    views = [r for r in results if "hidden_tabs" in r]
    assert len(views) == 1
    return views[0]


def _persistent_app_ids(services: dict, agent_id: str) -> list[str]:
    return sorted(
        t.app_id for t in services["app_tab_mgr"].list_open_apps(agent_id)
        if t.is_persistent
    )


def test_input_path_reports_hidden_tabs_and_omits_hidden_system_tabs() -> None:
    """With notes/diary hidden, the input view names them and drops their rows."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            # Default agent: both tiers visible, nothing reported hidden.
            full = _input_view(services, agent_id)
            assert full["hidden_tabs"] == []
            assert {"__notes__", "__diary__"} <= set(_persistent_app_ids(services, agent_id))

            # Hide both tiers on the agent, then step in as a human again.
            services["agent_mgr"].update_agent(
                agent_id, show_notes=False, show_diary=False)
            hidden = _input_view(services, agent_id)

            assert set(hidden["hidden_tabs"]) == {"__notes__", "__diary__"}
            ids = _persistent_app_ids(services, agent_id)
            assert "__notes__" not in ids
            assert "__diary__" not in ids
            # Other system tabs and the agent's input are still observable.
            assert {"__list_apps__", "__past_actions__", "__time__"} <= set(ids)
            assert hidden["input"] == {"input": "hello"}
        finally:
            stop_services(services)


def test_input_and_context_paths_project_same_visibility_state() -> None:
    """The human's input view and the context command leave the same system tabs."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            services["agent_mgr"].update_agent(
                agent_id,
                show_notes=False,
                show_diary=False,
                show_time=False,
                show_context_window=False,
            )

            view = _input_view(services, agent_id)
            after_input = _persistent_app_ids(services, agent_id)
            assert after_input == ["__list_apps__", "__past_actions__"]
            assert set(view["hidden_tabs"]) == {"__notes__", "__diary__"}

            dispatch(services, agent_id, {"command": "context"})
            assert _persistent_app_ids(services, agent_id) == after_input
        finally:
            stop_services(services)
