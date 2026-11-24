"""core/context_window tab-build smokes.

get_agent_context() assembles the tab-world and the ``__context_window__``
system tab reports the cost of that assembly. These smokes observe the CW tab's
stored state (budget + token count) across rebuilds — data, not wording — and
confirm it is stable and reflects the configured context budget.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from log_service import DbLogHandler


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (harness artifact, see sibling file)."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


def _cw_params(services: dict, agent_id: str) -> dict:
    tabs = [
        t for t in services["app_tab_mgr"].list_open_apps(agent_id)
        if t.app_id == "__context_window__"
    ]
    assert len(tabs) == 1
    return json.loads(tabs[0].params)


def test_context_window_tab_reflects_configured_budget() -> None:
    """The CW tab is created with the configured max_tokens and a real count."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            context = services["app_tab_mgr"].get_agent_context(
                agent_id, notes_manager=services.get("notes_manager"),
                show_context_window=True, context_window=512,
            )
            assert context
            params = _cw_params(services, agent_id)
            assert params["max_tokens"] == 512
            assert params["used_tokens"] > 0
        finally:
            stop_services(services)


def test_context_window_token_count_stable_across_rebuilds() -> None:
    """Repeated builds of an unchanged world report the same token count."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            counts = []
            for _ in range(2):
                mgr.get_agent_context(
                    agent_id, notes_manager=services.get("notes_manager"),
                    show_context_window=True, context_window=4096,
                )
                counts.append(_cw_params(services, agent_id)["used_tokens"])
            assert counts[0] == counts[1]
            assert counts[0] > 0
        finally:
            stop_services(services)
