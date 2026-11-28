"""Dead full-context render every turn in the deployed no-tiktoken CW path (#267).

In ``get_agent_context``'s no-tiktoken branch (``_TIKTOKEN_ENCODING is None`` —
the deployed config), the fixed-point loop ends with
``with_cw = _render_cw_section(used_tokens)``. That value is never read on this
path: the tiktoken branch is mutually exclusive, and the returned context comes
from the later ``refresh_interface()`` render. ``_render_cw_section`` is not a
cheap length calculation — it calls the CW handler's ``generate_interface`` and
copies/joins the whole assembled context — so every rebuild pays for one full
render whose result is discarded.

These are observation smokes: structural facts only (how many times the CW
renderer is invoked at each count, and the finalized count matching the
returned context), never interface wording. The redundant render is pinned as a
KNOWN BASELINE so deleting the dead assignment flips the assertion.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from core.app import app_manager as app_manager_mod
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


@pytest.fixture(autouse=True)
def _force_token_fallback(monkeypatch):
    """Pin the deployed no-tiktoken branch deterministically."""
    monkeypatch.setattr(app_manager_mod, "_TIKTOKEN_ENCODING", None)
    monkeypatch.setattr(app_manager_mod, "_TIKTOKEN_AVAILABLE", False)


def test_dead_final_render_is_invoked_once_more_than_needed(monkeypatch) -> None:
    """KNOWN BASELINE (#267): the finalized count is rendered three times.

    One render closes the fixed-point loop, the unused ``with_cw`` assignment
    renders the same count again (dead work), and ``refresh_interface`` renders
    it a third time for the returned context. Deleting the dead line leaves only
    the loop render and the refresh render, so the last three invocations stop
    being identical and this assertion flips.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            mgr = services["app_tab_mgr"]
            cw_handler = mgr._handlers["__context_window__"]

            seen: list[int] = []
            original = cw_handler.generate_interface

            def spy(params, tab_label=None):
                seen.append(params.get("used_tokens"))
                return original(params, tab_label=tab_label)

            monkeypatch.setattr(cw_handler, "generate_interface", spy)

            context = mgr.get_agent_context(
                aid, notes_manager=services["notes_manager"],
                show_context_window=True)

            # Control (#157): the finalized count still matches the returned
            # context exactly, and the CW section is present in that context.
            cw_tabs = [t for t in mgr.list_open_apps(aid)
                       if t.app_id == "__context_window__"]
            assert len(cw_tabs) == 1
            stored = json.loads(cw_tabs[0].params)
            assert stored["used_tokens"] == len(context) // 4
            assert "[Context Window]" in context

            # Baseline (#267): the dead assignment renders the fixed point a
            # third time. A fix that removes it leaves only two trailing renders
            # of the final count, flipping this assertion.
            assert seen, "CW handler was never rendered"
            final = seen[-1]
            assert seen[-3:] == [final, final, final], seen
        finally:
            stop_services(services)
