"""Window build: the context-window tab must tolerate stored param values.

``core/context_window/handler.py`` renders the persistent ``__context_window__``
tab on every context rebuild from its stored tab params. Normal flows store
integers there (``app_manager.py:1202``), but the same tab params are reachable
through the shared ``update_tab_params`` path used by app-emitted
``_update_tabs`` operations. A non-numeric value currently reaches plain
arithmetic in the handler and aborts the whole context build.

The control smoke below observes the normal (int params) build. The xfail smoke
documents the unguarded path as a product bug for the fix department; per the
testing rules this file does not assert rendered wording and does not change
product code.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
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


def _agent_with_context_tab(tmp: Path):
    services, agent_id = make_services(tmp)
    mgr = services["app_tab_mgr"]
    mgr.get_agent_context(agent_id, show_context_window=True, context_window=4096)
    cw = [t for t in mgr.list_open_apps(agent_id)
          if t.app_id == "__context_window__"]
    assert len(cw) == 1
    return services, agent_id, cw[0].id


def test_integer_context_params_build_context() -> None:
    """Normal integer params keep the rebuild alive (control)."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id, cw_id = _agent_with_context_tab(Path(tmp))
        try:
            services["app_tab_mgr"].update_tab_params(
                cw_id, {"used_tokens": 12, "max_tokens": 4096}, agent_id=agent_id)
            text = services["app_tab_mgr"].get_agent_context(
                agent_id, show_context_window=True, context_window=4096)
            assert isinstance(text, str) and text
        finally:
            stop_services(services)


@pytest.mark.xfail(
    strict=False,
    reason=("product bug: a non-numeric used_tokens/max_tokens on the "
            "__context_window__ tab reaches arithmetic at "
            "core/context_window/handler.py:18-19 and aborts get_agent_context"),
)
@pytest.mark.parametrize("params", [
    {"used_tokens": "abc", "max_tokens": 4096},
    {"used_tokens": 10, "max_tokens": "abc"},
    {"used_tokens": None, "max_tokens": None},
])
def test_nonnumeric_context_params_survive_rebuild(params: dict) -> None:
    """A forged non-numeric param must not take down the whole context build."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id, cw_id = _agent_with_context_tab(Path(tmp))
        try:
            services["app_tab_mgr"].update_tab_params(
                cw_id, params, agent_id=agent_id)
            text = services["app_tab_mgr"].get_agent_context(
                agent_id, show_context_window=True, context_window=4096)
            assert isinstance(text, str)
        finally:
            stop_services(services)
