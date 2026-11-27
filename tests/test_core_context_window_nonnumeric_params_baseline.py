"""Non-numeric ``__context_window__`` params crash the window build (#257).

``ContextWindowHandler.generate_interface`` computes ``max_tokens > 0`` and
``used_tokens / max_tokens`` on raw stored params with no coercion. A model can
set those params on the shared system tab through the ``open`` command (or an
app-emitted ``_open_tabs``) on both the simulator and production paths, and
``open_app`` renders the interface synchronously. A non-numeric value therefore
raises ``TypeError`` out of the dispatch funnel instead of producing a bounded
usage line (open issue #257).

These are observation smokes: structural facts only (that a numeric build
succeeds and stores the values we set, and that a non-numeric value raises),
never rendered wording, ids or timestamps. The crash is pinned as a KNOWN
BASELINE so a defensive-coercion fix can flip the last assertion.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, stop_services
from log_service import DbLogHandler


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (shared harness artifact)."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


def _window_tabs(services: dict, agent_id: str) -> list:
    return [t for t in services["app_tab_mgr"].list_open_apps(agent_id)
            if t.app_id == "__context_window__"]


def test_numeric_window_params_open_and_build_cleanly() -> None:
    """Control: ordinary numeric params open, persist and build a context."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            aid = services["agent_mgr"].create_agent(
                name="window-numeric").agent_id

            results = dispatch(services, aid, {
                "command": "open", "app_id": "__context_window__",
                "params": {"used_tokens": 100, "max_tokens": 4096},
            })
            assert any(r.get("type") == "result" and r.get("command") == "open"
                       for r in results)

            stored = [json.loads(t.params) for t in _window_tabs(services, aid)]
            # The build replaces `used_tokens` with the live token count, but
            # the numeric budget we set survives; both stay plain numbers.
            assert any(
                p.get("max_tokens") == 4096
                and isinstance(p.get("used_tokens"), (int, float))
                for p in stored
            )

            context = services["app_tab_mgr"].get_agent_context(
                aid, notes_manager=services["notes_manager"],
                show_context_window=True,
            )
            assert context
        finally:
            stop_services(services)


@pytest.mark.parametrize("params", [
    {"used_tokens": "abc"},
    {"max_tokens": "abc"},
])
def test_nonnumeric_window_params_crash_the_open_path(params: dict) -> None:
    """KNOWN BASELINE (#257): a non-numeric param escapes the open funnel.

    A coercion fix at the renderer (and/or the open choke point) must make the
    same dispatch succeed with a bounded usage line; flip this assertion then.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            aid = services["agent_mgr"].create_agent(
                name="window-nonnumeric").agent_id

            with pytest.raises(TypeError):
                dispatch(services, aid, {
                    "command": "open", "app_id": "__context_window__",
                    "params": params,
                })
        finally:
            stop_services(services)
