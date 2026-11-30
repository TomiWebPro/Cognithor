"""Smoke: time/context progression edges — ratio rewind, CW-only world, history.

Sibling smokes cover the ratio *increase* direction, alarm ordering, context
visibility flags and budget accounting with other tabs present. Left unobserved:
lowering the ratio after a real alarm is due (a pending alarm can move back out
of due state without ever firing), the fired alarm id reaching the rebuilt
context, a context whose only section is ``__context_window__`` across budget
changes, and the past-action service that feeds ``__past_actions__`` (trim
survivors, peer isolation, single vs batch ordering under tied timestamps).

Observations are state we supplied — alarm ids/partitions, note/diary markers,
stored CW params, past-action ids and contents — never rendered wording. The
``show_notes=False`` leak is recorded as a non-strict xfail and reported.
"""

from __future__ import annotations

import datetime
import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, stop_services
from core.app.app_manager import _count_tokens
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


def _due_real_alarm(services: dict, agent_id: str, message: str = "tick") -> str:
    """Anchor the clock, set a real alarm, then rewind so it is due but unfired."""
    services["alarm_scheduler"].stop()  # drive the boundary explicitly
    anchor = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    services["time_svc"].set_config(
        real_epoch=anchor.isoformat(), agent_epoch=anchor.isoformat(), ratio=5.0)
    alarm_id = services["alarm_svc"].set_alarm(
        agent_id, (anchor + datetime.timedelta(seconds=4)).isoformat(),
        time_type="real", message=message)
    services["time_svc"].set_config(
        real_epoch=(anchor - datetime.timedelta(seconds=5)).isoformat())
    assert services["alarm_svc"].count_pending_alarms(agent_id) == 1
    return alarm_id


def test_lowering_ratio_returns_due_real_alarm_to_pending() -> None:
    """A ratio drop moves an already-due alarm back to pending, then it fires."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            alarms = services["alarm_svc"]
            alarm_id = _due_real_alarm(services, agent_id)
            stored = alarms.get_pending_alarms(agent_id)[0]["alarm_time"]

            services["time_svc"].set_config(ratio=1.0)
            assert alarms.check_alarms(agent_id) == []
            assert [a["id"] for a in alarms.get_pending_alarms(agent_id)] == [alarm_id]
            assert alarms.get_triggered_alarms(agent_id) == []
            assert alarms.get_pending_alarms(agent_id)[0]["alarm_time"] == stored

            services["time_svc"].set_config(ratio=5.0)
            assert [a["id"] for a in alarms.check_alarms(agent_id)] == [alarm_id]
            assert alarms.check_alarms(agent_id) == []
        finally:
            stop_services(services)


def test_fired_alarm_id_reaches_rebuilt_context() -> None:
    """The dispatch path fires a due real alarm and shows its id in the world."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            alarms = services["alarm_svc"]
            alarm_id = _due_real_alarm(services, agent_id, message="alarm-marker")

            results = dispatch(services, agent_id, {"command": "context"})
            contexts = [r["content"] for r in results if r.get("type") == "context"]
            assert contexts
            assert alarm_id in contexts[-1]
            assert [a["id"] for a in alarms.get_triggered_alarms(agent_id)] == [alarm_id]

            # The next rebuild keeps the alarm discoverable by id.
            again = dispatch(services, agent_id, {"command": "context"})
            followups = [r["content"] for r in again if r.get("type") == "context"]
            assert alarm_id in followups[-1]
        finally:
            stop_services(services)


@pytest.mark.xfail(
    strict=True,
    reason=(
        "open #267/#298: the no-tiktoken CW path converges on a length heuristic "
        "before the encoder is lazily loaded, so the stored used_tokens (42) "
        "disagrees with the returned context token count (62)"
    ),
)
def test_context_window_only_world_refreshes_budget_and_tokens() -> None:
    """With other tabs hidden, the CW tab is the sole section and stays exact."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            services["diary_svc"].append_diary(
                agent_id, "DIARY-MARKER", time_svc=services["time_svc"])
            mgr = services["app_tab_mgr"]

            for budget in (4096, 512, 4096):
                ctx = mgr.get_agent_context(
                    agent_id, notes_manager=services["notes_manager"],
                    show_notes=False, show_diary=False, show_time=False,
                    show_context_window=True, context_window=budget)
                assert "DIARY-MARKER" not in ctx
                tabs = [t for t in mgr.list_open_apps(agent_id)
                        if t.app_id == "__context_window__"]
                assert len(tabs) == 1
                params = json.loads(tabs[0].params)
                assert params["max_tokens"] == budget
                assert params["used_tokens"] == _count_tokens(ctx)
                assert params["used_tokens"] > 0
        finally:
            stop_services(services)


def test_trim_actions_keeps_latest_rows_and_peer_unchanged() -> None:
    """The trim cap deletes only the oldest rows of the acting agent."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            peer = services["agent_mgr"].create_agent(name="peer").agent_id
            actions = services["past_actions_svc"]
            mine = [f"mine-{i}" for i in range(6)]
            theirs = [f"theirs-{i}" for i in range(4)]
            for marker in mine:
                actions.record_action(agent_id, "assistant", marker)
            for marker in theirs:
                actions.record_action(peer, "assistant", marker)

            assert actions.trim_actions(agent_id, 3) == 3
            assert actions.count_actions(agent_id) == 3
            assert [r.content for r in actions.get_recent_actions(agent_id, 10)] == mine[-3:]
            assert actions.count_actions(peer) == 4
            assert [r.content for r in actions.get_recent_actions(peer, 10)] == theirs
            assert actions.trim_actions(agent_id, 100) == 0
        finally:
            stop_services(services)


def test_single_and_batch_recent_actions_agree_with_tied_timestamps() -> None:
    """Tied created_at rows keep the same ids in both history read paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            actions = services["past_actions_svc"]
            for i in range(4):
                rec = actions.record_action(agent_id, "assistant", f"marker-{i}")
                services["svc"].execute(
                    "UPDATE past_actions SET created_at = ? WHERE id = ?",
                    ("2020-01-01 00:00:00", rec.id),
                )

            single = [r.id for r in actions.get_recent_actions(agent_id, 2)]
            batch = actions.batch_get_recent_actions([agent_id], 2)
            assert batch == {agent_id: actions.get_recent_actions(agent_id, 2)}
            assert [r.id for r in batch[agent_id]] == single
            assert actions.batch_get_recent_actions([agent_id], 0) == {agent_id: []}
            assert actions.batch_get_recent_actions([]) == {}
        finally:
            stop_services(services)


@pytest.mark.xfail(reason="drift: ensure_persistent_tabs hides __notes__ (app_manager.py:801-814) but get_agent_context still syncs per-note tabs at :1091-1093, rendering their bodies", strict=True)
def test_hidden_notes_flag_does_not_leak_note_body() -> None:
    """Hiding notes should keep the note body out of the rebuilt world."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            services["notes_manager"].create_note(
                agent_id, "Hidden", "NOTE-BODY-MARKER", 100)
            ctx = services["app_tab_mgr"].get_agent_context(
                agent_id, notes_manager=services["notes_manager"],
                show_notes=False, show_diary=False, show_time=False)
            assert "NOTE-BODY-MARKER" not in ctx
        finally:
            stop_services(services)
