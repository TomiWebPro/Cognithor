"""Regression tests for the context-window budget and assembly-only compaction."""

from __future__ import annotations

import json

import pytest

from app_check import install_app, make_services, stop_services
from core.app.app_manager import AppHandler

APP = "list_directory"
BODY = "x" * 20_000


class _SizedHandler(AppHandler):
    def generate_interface(self, params, tab_label=None) -> str:
        return "[BIG]\n" + BODY


@pytest.fixture
def open_tab(tmp_path):
    services, agent_id = make_services(tmp_path)
    try:
        services["alarm_scheduler"].stop()
        manager = services["app_tab_mgr"]
        install_app(services, agent_id, APP)
        manager.register_handler(APP, _SizedHandler())
        tab_id, interface = manager.open_app(agent_id, APP, tab_label="Large")
        assert BODY in interface
        yield manager, agent_id, tab_id
    finally:
        stop_services(services)


@pytest.mark.parametrize(
    ("configured_budget", "context_window"),
    [(32_000, 1024), (4096, 40_000)],
    ids=["agent-window", "configured-budget"],
)
def test_tighter_budget_compacts_only_the_assembled_context(
    open_tab, configured_budget, context_window,
):
    manager, agent_id, tab_id = open_tab
    manager.context_char_budget = configured_budget
    before = manager.get_open_app(tab_id, agent_id=agent_id)

    context = manager.get_agent_context(
        agent_id, show_context_window=True, context_window=context_window,
    )
    window = next(
        tab for tab in manager.list_open_apps(agent_id)
        if tab.app_id == "__context_window__"
    )

    assert "[compacted:" in context
    assert BODY not in context
    after = manager.get_open_app(tab_id, agent_id=agent_id)
    assert (after.interface_text, after.params) == (before.interface_text, before.params)
    assert BODY in manager.refresh_interface(tab_id, agent_id=agent_id)
    params = json.loads(window.params)
    assert 0 < params["used_tokens"] <= params["max_tokens"] == context_window


def test_large_window_leaves_the_tab_visible(open_tab):
    manager, agent_id, _tab_id = open_tab
    context = manager.get_agent_context(agent_id, context_window=40_000)
    assert BODY in context
    assert "[compacted:" not in context


def test_disabled_budgets_leave_the_tab_visible(open_tab):
    manager, agent_id, _tab_id = open_tab
    manager.context_char_budget = 0

    context = manager.get_agent_context(agent_id, context_window=0)

    assert BODY in context
    assert "[compacted:" not in context
