"""Tabs are laid out stable-first so provider prefix caching survives (Q02).

Provider caching discounts only the byte-identical *start* of a prompt. The
rolling Past Actions log used to render as tab 2, so the first evicted row
shifted everything below it and cache reuse fell to 0-9.4% on long jobs.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from app_check import install_app, make_services, stop_services
from core.app.app_manager import AgentOpenAppRecord
from core.app.context_render import order_for_prefix_cache


def _record(app_id: str, *, persistent: bool = False, tab_id: str = "") -> AgentOpenAppRecord:
    return AgentOpenAppRecord(
        id=tab_id or app_id, agent_id="agent-1", app_id=app_id, is_persistent=persistent,
    )


def test_order_is_stable_tabs_then_log_then_per_turn_tabs() -> None:
    records = [
        _record("__list_apps__", persistent=True),
        _record("__past_actions__", persistent=True),
        _record("__notes__", persistent=True),
        _record("__diary__", persistent=True),
        _record("__time__", persistent=True),
        _record("read_from_file", tab_id="a"),
        _record("__note__"),
        _record("read_from_file", tab_id="b"),
        _record("pinned_app", persistent=True),
    ]

    ordered = [r.id for r in order_for_prefix_cache(records)]

    assert ordered == [
        "__list_apps__", "__notes__", "__diary__", "pinned_app",  # persistent
        "a", "b",                                                  # opening order
        "__past_actions__",                                        # rolling log
        "__note__", "__time__",                                    # change every turn
    ]


def _build(services: dict, agent_id: str, max_past_actions: int) -> str:
    mgr = services["app_tab_mgr"]
    notes = services["notes_manager"]
    mgr.advance_turn(agent_id, notes_manager=notes)
    return mgr.get_agent_context(
        agent_id, max_past_actions=max_past_actions, show_context_window=True,
        context_window=100_000, notes_manager=notes,
    )


def test_prefix_before_past_actions_survives_a_sliding_window() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "read_from_file")
            services["diary_svc"].append_diary(agent_id, "long-lived decision")
            # A note tab renders a countdown that changes on every turn; it is
            # opened before the file tab so a plain opening order would put it
            # in front of cacheable content.
            services["notes_manager"].create_note(agent_id, title="scratch", content="n")
            services["app_tab_mgr"].open_app(agent_id, "read_from_file", tab_label="spec.md")
            log = services["past_actions_svc"]
            for i in range(6):
                log.record_action(agent_id, "assistant", f"seed row {i}")

            before = _build(services, agent_id, 5)
            log.record_action(agent_id, "assistant", "newest row")
            after = _build(services, agent_id, 5)
        finally:
            stop_services(services)

    # The window really slid: this is the case that used to reset the prefix.
    assert "seed row 1" in before and "seed row 1" not in after
    assert "newest row" in after

    shared = os.path.commonprefix([before, after])
    for stable in ("[Available Apps]", "[Notes]", "long-lived decision", "(spec.md)"):
        assert stable in shared, stable
    assert "[Past Actions]" in shared

    # Per-turn tabs come after the log, and the meter stays last.
    positions = [after.index(marker) for marker in (
        "[Past Actions]", "[Note: scratch]", "[Time]", "[Context Window]")]
    assert positions == sorted(positions)


def test_unfilled_log_is_itself_a_reusable_prefix() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, "read_from_file")
            services["notes_manager"].create_note(agent_id, title="scratch", content="n")
            log = services["past_actions_svc"]
            for i in range(3):
                log.record_action(agent_id, "assistant", f"seed row {i}")
            before = _build(services, agent_id, 50)
            log.record_action(agent_id, "assistant", "newest row")
            after = _build(services, agent_id, 50)
        finally:
            stop_services(services)

    # Append-only phase: rows already sent stay inside the shared prefix even
    # though the note countdown and the clock changed.
    shared = os.path.commonprefix([before, after])
    assert "seed row 2" in shared
