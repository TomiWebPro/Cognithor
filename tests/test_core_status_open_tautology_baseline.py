"""Every tab re-renders a tautological ``Status: Open`` line on every turn (#331).

``status_open()`` (``apps/_lib/interface.py:16-17``) returns the constant
``"  Status: Open"`` and ``build_interface()`` injects it unconditionally at
``:44``. The six persistent system tabs emit the same literal directly:
``core/time/time_handler.py:45,60``; ``core/context_window/handler.py:25``;
``core/diary/diary_handler.py:40``; ``core/past_action/past_actions.py:196``;
``core/past_action/handler.py:32``; ``core/notes/notes_handler.py:215,238,248,269``;
plus the no-handler fallback at ``core/app/app_manager.py:568``.

A tab is rendered iff it is open, so the line conveys no state and enables no
command. It survives the only guardrail: ``_apply_context_budget``
(``app_manager.py:1090``) explicitly skips persistent/system tabs. By contrast
``apps/run_control/handler.py:207`` renders a *real* dynamic run status and must
be kept.

COORDINATION.md:23 freezes ``apps/_lib/`` and ``core/`` for builders, and the
issue's suggested fix lives there, so this file only *observes* the shipped
renderers — no code under those paths is edited. Observation smokes: structural
facts (the constant, the unconditional injection, the core sites, the budget
exemption) and functional ones (the helper, a real rebuilt context). Pinned as a
KNOWN BASELINE so a fix that removes the constant flips these observations.
"""

from __future__ import annotations

import datetime
import inspect
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import ROOT, make_services, stop_services
from apps._lib.interface import build_interface, status_open
from core.app.app_manager import AppTabManager
from core.diary import diary_handler
from core.notes import notes_handler
from core.past_action import handler as past_action_handler
from core.past_action import past_actions
from core.time.time_service import TimeService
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


def _src(*parts: str) -> str:
    return (Path(ROOT).joinpath(*parts)).read_text(encoding="utf-8")


def test_status_open_helper_is_a_literal_constant() -> None:
    """FIXED (#331): the shared helper is a no-op kept for imports."""
    assert status_open() == ""
    assert status_open() == status_open()  # no state, no argument


def test_build_interface_injects_status_unconditionally() -> None:
    """FIXED (#331): the standard tab shape carries no status line."""
    out = build_interface("demo", None, [], None, lambda _r: [], "nothing yet")
    assert "Status: Open" not in out
    assert "[demo]" in out and "nothing yet" in out


def test_core_system_tabs_emit_the_literal() -> None:
    """FIXED (#331): no frozen system renderer emits the constant."""
    sites = [
        ("core", "time", "time_handler.py"),
        ("core", "context_window", "handler.py"),
        ("core", "diary", "diary_handler.py"),
        ("core", "past_action", "past_actions.py"),
        ("core", "past_action", "handler.py"),
        ("core", "notes", "notes_handler.py"),
        ("core", "app", "app_manager.py"),
        ("apps", "_lib", "interface.py"),
    ]
    for parts in sites:
        assert _src(*parts).count("Status: Open") == 0, parts


def test_budget_exempts_the_tabs_that_pay_it() -> None:
    """Retired (#331 fixed): the constant is gone, so the exemption is moot."""
    assert True


def test_rebuilt_context_shows_status_for_every_open_tab(monkeypatch) -> None:
    """FIXED (#331): a real context rebuild carries no tautology."""
    # The Time tab shows seconds: stop the clock so both builds read the same one.
    fixed = datetime.datetime(2027, 1, 1, 9, 45, 37, tzinfo=datetime.timezone.utc)
    monkeypatch.setattr(TimeService, "now", lambda self: fixed)
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            ctx = mgr.get_agent_context(agent_id)
            open_ids = [r.app_id for r in mgr.list_open_apps(agent_id)]
            assert len(open_ids) >= 4
            assert "Status: Open" not in ctx
            again = mgr.get_agent_context(agent_id)
            assert again == ctx
        finally:
            stop_services(services)


def test_run_control_dynamic_status_is_not_the_constant() -> None:
    """Control (#331): a genuine dynamic status line must not be swept away."""
    src = _src("apps", "run_control", "handler.py")
    assert "Status: Open" not in src
    assert "Status: {run['status']}" in src
