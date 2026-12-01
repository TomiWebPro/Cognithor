"""core/time alarm progression + core/context_window context-build smokes.

Observe simulated-time alarms moving from pending -> fired -> acknowledged as
the agent clock advances, and observe get_agent_context() assembling the
persistent tab-world (flags + soft budget) without asserting wording.
"""

from __future__ import annotations

import datetime as dt
import tempfile
import time
from pathlib import Path

from app_check import dispatch, install_app, make_services, stop_services


def _context(services: dict, agent_id: str) -> str:
    return next(
        r["content"] for r in dispatch(services, agent_id, {"command": "context"})
        if r.get("type") == "context"
    )


def _persistent(services: dict, agent_id: str) -> list[str]:
    tabs = next(
        r["data"] for r in dispatch(services, agent_id, {"command": "tabs"})
        if r.get("command") == "tabs"
    )
    return sorted(t["app_id"] for t in tabs if t["is_persistent"])


def test_alarm_lifecycle_progresses_with_agent_clock() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            time_svc, alarms = services["time_svc"], services["alarm_svc"]
            now = time_svc.now()
            alarm_id = alarms.set_alarm(
                agent_id, (now + dt.timedelta(seconds=5)).isoformat(), message="wake-up",
            )
            assert alarm_id
            assert [a["id"] for a in alarms.get_pending_alarms(agent_id)] == [alarm_id]
            assert alarms.check_alarms(agent_id) == []

            # Advance the agent clock past the alarm without touching real time.
            time_svc.set_config(agent_epoch=(now + dt.timedelta(seconds=10)).isoformat())
            fired = alarms.check_alarms(agent_id)
            assert [a["id"] for a in fired] == [alarm_id]
            assert fired[0]["message"] == "wake-up"
            assert alarms.get_pending_alarms(agent_id) == []
            assert [a["id"] for a in alarms.get_triggered_alarms(agent_id)] == [alarm_id]

            # Acknowledgement clears it, and a second ack is a clean no-op.
            assert alarms.acknowledge_alarm(alarm_id, agent_id) is True
            assert alarms.get_triggered_alarms(agent_id) == []
            assert alarms.acknowledge_alarm(alarm_id, agent_id) is False

            # A different agent never observes this agent's fired alarm.
            other = services["agent_mgr"].create_agent(name="alarm-other").agent_id
            assert alarms.get_triggered_alarms(other) == []
        finally:
            stop_services(services)


def test_wait_until_outcome_observable_through_dispatch() -> None:
    """wait_until advances the agent clock and its outcome is observable in-turn."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            target = (services["time_svc"].now() + dt.timedelta(seconds=2)).isoformat()
            results = dispatch(services, agent_id, {"command": "wait_until", "time": target})
            outcome = next(r["data"] for r in results if r.get("command") == "wait_until")
            assert outcome["status"] == "finished_waiting"
            assert outcome["duration_seconds"] > 0

            actions = [
                r.content for r in services["past_actions_svc"].get_recent_actions(agent_id, 50)
                if r.role == "assistant"
            ]
            assert any(outcome["status"] in a for a in actions)
            assert _context(services, agent_id)
        finally:
            stop_services(services)


def test_agent_time_ratio_scales_progression() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            time_svc = services["time_svc"]
            time_svc.set_ratio(5.0)
            assert time_svc.get_ratio() == 5.0
            before = time_svc.now()
            time.sleep(0.2)
            elapsed = (time_svc.now() - before).total_seconds()
            # ~1.0 agent seconds expected; loose bounds avoid timing flakiness.
            assert 0.4 < elapsed < 2.5
        finally:
            stop_services(services)


def test_context_build_honours_system_tab_flags() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            notes = services.get("notes_manager")

            def build(**flags) -> list[str]:
                mgr.get_agent_context(agent_id, notes_manager=notes, **flags)
                return _persistent(services, agent_id)

            all_tabs = build(
                show_notes=True, show_diary=True, show_time=True, show_context_window=True,
            )
            assert len(all_tabs) == 6

            minimal = build(
                show_notes=False, show_diary=False, show_time=False, show_context_window=False,
            )
            assert len(minimal) < len(all_tabs)

            restored = build(
                show_notes=True, show_diary=True, show_time=True, show_context_window=True,
            )
            assert restored == all_tabs
            assert _context(services, agent_id)
        finally:
            stop_services(services)


def test_context_budget_compaction_is_ephemeral() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = tmp / "work"
        work.mkdir()
        for i in range(40):
            (work / f"file_{i:02d}_with_a_long_name_to_fatten_the_tab.txt").write_text("x" * 10)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "list_directory")
            dispatch(services, agent_id, {
                "command": "open", "app_id": "list_directory", "tab_label": "Big",
                "params": {"path": str(work)},
            })
            dispatch(services, agent_id, {
                "command": "execute", "app_id": "list_directory", "tab_label": "Big",
                "action": {"path": str(work)},
            })

            mgr = services["app_tab_mgr"]
            notes = services.get("notes_manager")

            def build() -> str:
                # Direct build: dispatch('context') would add past actions and
                # inflate the very context being measured.
                return mgr.get_agent_context(agent_id, notes_manager=notes)

            original_budget = mgr.context_char_budget
            try:
                def persistent_ids() -> list[str]:
                    # Read directly: dispatching 'tabs' would add past actions
                    # and change the context between the two builds.
                    return sorted(
                        t.app_id for t in mgr.list_open_apps(agent_id) if t.is_persistent
                    )

                default_ctx = build()
                persistent_before = persistent_ids()

                # Budget must sit below the fixture size (~1.9k after the
                # list_directory tab caps) so compaction engages.
                mgr.context_char_budget = 1000
                compacted = build()
                assert len(compacted) < len(default_ctx)
                assert "tabs hidden by context budget" in compacted
                # Persistent/system tabs are never compacted away.
                assert persistent_ids() == persistent_before

                mgr.context_char_budget = original_budget
                restored = build()
                assert len(restored) > len(compacted)
            finally:
                mgr.context_char_budget = original_budget
        finally:
            stop_services(services)
