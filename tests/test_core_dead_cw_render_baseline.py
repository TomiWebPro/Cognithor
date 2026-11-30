"""No dead full-context render in the no-tiktoken CW path (#267).

``get_agent_context``'s count loop renders the CW section for a candidate
count, recounts the assembled context, and stops at the fixed point. The
returned context comes from the later ``refresh_interface()`` render of that
same finalized count. Issue #267's extra, never-read ``with_cw`` render is
gone: the final count is rendered exactly twice — once to verify the fixed
point, once for the returned context.

These are observation smokes: structural facts only (how many times the CW
renderer is invoked at each count, and the finalized count matching the
returned context), never interface wording.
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


def test_no_dead_final_render_remains(monkeypatch) -> None:
    """#267 fixed: the finalized count is rendered exactly twice.

    One render closes the fixed-point loop (the candidate whose count equals
    itself), and ``refresh_interface`` renders it again for the returned
    context. The old unused ``with_cw`` assignment rendered it a third time;
    that extra render is gone.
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

            # #267 fixed: the final count appears twice (fixed-point probe +
            # refresh); a third identical render would be the dead assignment.
            assert seen, "CW handler was never rendered"
            final = seen[-1]
            assert seen[-2:] == [final, final], seen
            assert seen.count(final) == 2, seen
        finally:
            stop_services(services)
