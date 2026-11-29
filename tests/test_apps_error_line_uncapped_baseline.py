"""Shared error_line() is uncapped; failed edit_file re-renders the same path (#321).

``apps/_lib/interface.py::error_line`` interpolates ``result["error"]`` verbatim
(``:24-28``) with no ``truncate_text`` call, and every ``build_interface()``
caller inherits it. A model can open an ``edit_file`` tab with a
multi-thousand-character ``filePath`` pointing at a nonexistent file; the failed
execute then stores that string as both ``error`` and ``path`` and persists both
into tab params (``apps/edit_file/handler.py:22-36``). On the rebuilt interface
the same string is emitted three times: ``Target file:``, ``Error: File not
found:`` and ``File:`` (``:156-157,191,197``). Because state is tabs and never a
transcript (agent.md rule 1), that one-time request becomes a permanent per-turn
cost until the tab closes.

Observation smokes: drive a real failed ``edit_file`` execute through the tab
manager and READ how many times a unique long sentinel survives into the rebuilt
interface, plus a direct read of the shared helper's output. Structural only —
never interface wording or truncation glyph snapshots. Pinned as a KNOWN
BASELINE so capping ``error_line`` plus the edit_file render sites flips it.
"""

from __future__ import annotations

import inspect
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, load_handler_class, make_services, stop_services
from log_service import DbLogHandler

SENTINEL = "Z" * 3000
LABEL = "Oversized"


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


def test_failed_edit_file_echoes_oversized_path_three_times_known_baseline():
    """KNOWN BASELINE (#321): one failed execute renders the path 3x, uncapped."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "edit_file")
            mgr = services["app_tab_mgr"]
            action = {
                "filePath": SENTINEL,
                "oldString": "a",
                "newString": "b",
                "_tab_label": LABEL,
            }
            tab_id, _ = mgr.open_app(
                aid, "edit_file", tab_label=LABEL,
                params={k: v for k, v in action.items() if not k.startswith("_")},
            )
            handler = load_handler_class("edit_file")()
            result = handler.execute(action)
            assert result["success"] is False
            assert "File not found" in result["error"]
            assert result["path"] == SENTINEL

            # Apply the app-emitted tab update exactly the runner/simulator do,
            # then READ the rebuilt interface as the agent would see it.
            mgr.process_tab_operations(result, aid)
            rendered = mgr.refresh_interface(tab_id, agent_id=aid) or ""

            # Target file + Error + File detail: the same string three times,
            # each at full length (no truncate_text on this path).
            assert rendered.count(SENTINEL) == 3
            assert len(SENTINEL) > 300  # beyond any width cap a fix would apply
        finally:
            stop_services(services)


def test_shared_error_line_has_no_width_cap_known_baseline():
    """KNOWN BASELINE (#321): error_line() emits the raw error verbatim."""
    from apps._lib.interface import error_line

    line = error_line({"error": f"File not found: {SENTINEL}"})
    assert SENTINEL in line
    assert len(line) > len(SENTINEL)

    src = inspect.getsource(error_line)
    assert "truncate_text" not in src
    assert 'f"  Error: {err}"' in src
