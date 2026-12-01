"""core/time alarm progression + core/context window-build edge smokes.

The sibling files cover the pending -> fired -> acknowledged lifecycle, the
clock ratio and the CW tab's budget/token count. This file observes three edges
those leaves open: repeated alarm checks do not re-fire, visibility flags
actually add/remove system tab rows, and a disabled context budget (or a missing
tokenizer) never changes the assembled text accounting.

All observations are state (alarm rows, stored tab ids/params, returned text
presence), never rendered wording.
"""

from __future__ import annotations

import datetime as dt
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
from core.app import app_manager as app_manager_module
from log_service import DbLogHandler

APP = "list_directory"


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


def _persistent_app_ids(mgr, agent_id: str) -> list[str]:
    return sorted(
        t.app_id for t in mgr.list_open_apps(agent_id) if t.is_persistent
    )


def test_repeated_alarm_check_fires_once() -> None:
    """A due alarm is fired once; later checks do not duplicate its trigger."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            time_svc, alarms = services["time_svc"], services["alarm_svc"]
            now = time_svc.now()
            alarm_id = alarms.set_alarm(
                agent_id, (now + dt.timedelta(seconds=1)).isoformat(), message="once",
            )
            time_svc.set_config(
                agent_epoch=(now + dt.timedelta(seconds=5)).isoformat()
            )

            first = [a["id"] for a in alarms.check_alarms(agent_id)]
            second = alarms.check_alarms(agent_id)

            assert first == [alarm_id]
            assert second == []
            assert [a["id"] for a in alarms.get_triggered_alarms(agent_id)] == first
            assert alarms.get_pending_alarms(agent_id) == []
        finally:
            stop_services(services)


def test_visibility_flags_remove_and_restore_system_tabs() -> None:
    """The four visibility flags govern which system tab rows exist in storage."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            notes = services["notes_manager"]
            all_flags = dict(
                show_notes=True, show_diary=True, show_time=True,
                show_context_window=True,
            )

            mgr.get_agent_context(agent_id, notes_manager=notes, **all_flags)
            full = _persistent_app_ids(mgr, agent_id)
            assert len(full) == 6

            no_cw = dict(all_flags, show_context_window=False)
            mgr.get_agent_context(agent_id, notes_manager=notes, **no_cw)
            assert "__context_window__" not in _persistent_app_ids(mgr, agent_id)

            mgr.get_agent_context(
                agent_id, notes_manager=notes,
                show_notes=False, show_diary=False, show_time=False,
                show_context_window=False,
            )
            assert _persistent_app_ids(mgr, agent_id) == [
                "__list_apps__", "__past_actions__",
            ]

            mgr.get_agent_context(agent_id, notes_manager=notes, **all_flags)
            assert _persistent_app_ids(mgr, agent_id) == full
        finally:
            stop_services(services)


def test_nonpositive_context_budget_never_compacts() -> None:
    """A budget <= 0 disables compaction, keeping the assembled text whole."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            install_app(services, agent_id, APP)
            mgr.register_handler(APP, _SizedHandler())
            mgr.open_app(agent_id, APP, params={"n": 6000})
            original = mgr.context_char_budget
            try:
                mgr.context_char_budget = 0
                disabled = mgr.get_agent_context(agent_id)
                assert "[compacted:" not in disabled
                assert "x" * 6000 in disabled

                mgr.context_char_budget = 1000
                compacted = mgr.get_agent_context(agent_id)
                # Issue #259: the budget first compacts bodies, then drops
                # whole low-priority sections behind a hidden-tabs marker when
                # headers alone still exceed it. Either way the full text is
                # gone and the result stays bounded.
                assert "x" * 6000 not in compacted
                assert ("[compacted:" in compacted
                        or "hidden by context budget" in compacted)
            finally:
                mgr.context_char_budget = original
        finally:
            stop_services(services)


def test_count_tokens_falls_back_without_tiktoken(monkeypatch) -> None:
    """Without the tokenizer the CW count is a deterministic length-derived value."""
    monkeypatch.setattr(app_manager_module, "_TIKTOKEN_ENCODING", None)
    monkeypatch.setattr(app_manager_module, "_TIKTOKEN_AVAILABLE", False)
    assert app_manager_module._count_tokens("abcd") == 1
    assert app_manager_module._count_tokens("") == 0


class _SizedHandler:
    """Minimal handler whose interface body length is set by the ``n`` param."""

    def generate_interface(self, params, tab_label=None) -> str:
        return "[SIZED]\n" + "x" * int(params.get("n", 0))
