"""Runner/simulator parity: fired clamp, missing-time batch order, slash keys.

agent.md (Testing rules) makes ``sim_agent_service/simulator.py::_dispatch`` the
contract: the same command driven through ``AgentRunner._handle_commands_in_order``
must leave the same observable state. Sibling parity smokes stop at the stored
alarm row / immediate outcome; this file observes three combinations they miss:

* a clamped ``set_alarm`` message *after* the alarm fires (notification view);
* a multi-command batch whose first item has no time (outcome ordering);
* leading-slash shortcut-key objects (``{"/set_alarm": {...}}``);
* stacked note/diary coercions inside a single batch.

Observations are state we set — stored rows, parsed outcome sequences, note and
diary tuples — never the wording of a rendered interface or a log line.
"""

from __future__ import annotations

import datetime
import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, stop_services
from core.agent.runner import AgentRunner
from core.time.alarm_service import collect_alarm_notification
from log_service import DbLogHandler

FUTURE = "2099-01-01T00:00:00+00:00"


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


def _runner(services: dict) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=None,  # command handling never calls the LLM
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _drive(services: dict, aid: str, path: str, payload) -> None:
    if path == "sim":
        dispatch(services, aid, payload)
    else:
        agent = services["agent_mgr"].get_agent(aid)
        _runner(services)._handle_commands_in_order(json.dumps(payload), agent, aid)


def _fresh(services: dict, name: str) -> str:
    return services["agent_mgr"].create_agent(name=name).agent_id


def _assistant_outcomes(services: dict, aid: str) -> list:
    """Ordered assistant past-action payloads (user rows are path-specific noise)."""
    outcomes = []
    for row in services["past_actions_svc"].get_recent_actions(aid, 100):
        if row.role != "assistant":
            continue
        try:
            outcomes.append(json.loads(row.content))
        except (ValueError, TypeError):
            outcomes.append(row.content)
    return outcomes


def _domain_state(services: dict, aid: str) -> dict:
    """The world a slash / coercion command could disturb, excluding random ids."""
    return {
        "tabs": sorted(t.app_id for t in services["app_tab_mgr"].list_open_apps(aid)
                       if not t.is_persistent),
        "notes": [(n["title"], n["content"])
                  for n in services["notes_manager"].list_notes(aid)],
        "diary": [e.content for e in services["diary_svc"].list_entries(aid)],
        "alarms": [(a["message"], a["time_type"])
                   for a in services["alarm_svc"].list_alarms(aid)],
    }


def _anchor(services: dict) -> datetime.datetime:
    anchor = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    services["time_svc"].set_config(
        real_epoch=anchor.isoformat(),
        agent_epoch=anchor.isoformat(),
        ratio=1.0,
    )
    return anchor


def _rewind(services: dict, anchor: datetime.datetime, seconds: float) -> None:
    """Move agent time ~`seconds` ahead by moving real_epoch backwards."""
    services["time_svc"].set_config(
        real_epoch=(anchor - datetime.timedelta(seconds=seconds)).isoformat()
    )


def test_clamped_message_survives_firing_on_both_paths() -> None:
    """The 500-char command-layer clamp is what fires and rings on both paths."""
    message = "x" * 700
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()  # fire the boundary explicitly
            anchor = _anchor(services)
            due = (services["time_svc"].now() + datetime.timedelta(seconds=10)).isoformat()
            seen = {}
            for path in ("sim", "run"):
                aid = _fresh(services, f"fired-clamp-{path}")
                _drive(services, aid, path, {
                    "command": "set_alarm", "time": due, "message": message,
                })
                assert len(services["alarm_svc"].list_alarms(aid)) == 1
                _rewind(services, anchor, 15)
                notification = collect_alarm_notification(services["alarm_svc"], aid)
                fired = services["alarm_svc"].get_triggered_alarms(aid)
                assert len(fired) == 1
                # The id in the banner is crypto-random, so compare the message
                # (and its ringing-view markers) rather than the whole string.
                seen[path] = fired[0]["message"]
                # The stored/fired message is the clamped value; the 501st
                # character never reaches the ringing view on either path.
                assert seen[path] == message[:500]
                assert message[:80] in notification and "…" in notification
                assert message[:501] not in notification
                # Restore the clock for the next path's own future alarm.
                services["time_svc"].set_config(real_epoch=anchor.isoformat())
            assert seen["sim"] == seen["run"]
        finally:
            stop_services(services)


def test_missing_time_batch_preserves_outcome_order_on_both_paths() -> None:
    """A time-less first command does not reorder the rest of a batched turn."""
    def _scrub(value):
        """Drop random ids: they differ per path and say nothing about order."""
        if isinstance(value, dict):
            return {
                k: ("<id>" if k.endswith("_id") and isinstance(v, str) else _scrub(v))
                for k, v in value.items()
            }
        if isinstance(value, list):
            return [_scrub(v) for v in value]
        return value

    batch = [
        {"command": "set_alarm", "time": ""},
        {"command": "create_note", "title": "ordered", "content": "body"},
        {"command": "write_diary", "content": "entry"},
    ]
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            seen = {}
            for path in ("sim", "run"):
                aid = _fresh(services, f"missing-batch-{path}")
                _drive(services, aid, path, batch)
                outcomes = _assistant_outcomes(services, aid)
                assert outcomes, "missing-time command must leave an observable outcome"
                assert isinstance(outcomes[0], dict) and "error" in outcomes[0]
                assert any(o.get("type") == "diary"
                           for o in outcomes[1:] if isinstance(o, dict))
                state = _domain_state(services, aid)
                assert len(state["notes"]) == 1
                assert state["diary"] == ["entry"]
                seen[path] = (_scrub(outcomes), _scrub(state))
            assert seen["sim"] == seen["run"]
        finally:
            stop_services(services)


@pytest.mark.parametrize("payload", [
    {"/set_alarm": {"time": FUTURE, "message": "m"}},
    {"/create_note": {"title": "x", "content": "y"}},
    {"/set_alarm": {"time": FUTURE}, "command": "/wait"},
])
def test_slash_shortcut_key_object_is_inert_on_both_paths(payload: dict) -> None:
    """Slash-prefixed shortcut keys are not normalized; both paths ignore them."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            seen = {}
            for path in ("sim", "run"):
                aid = _fresh(services, f"slash-key-{path}")
                _drive(services, aid, path, payload)
                seen[path] = _domain_state(services, aid)
                # Nothing was created: no alarm, note, diary row or app tab.
                assert seen[path]["alarms"] == []
                assert seen[path]["notes"] == []
                assert seen[path]["diary"] == []
            assert seen["sim"] == seen["run"]
        finally:
            stop_services(services)


def test_stacked_note_diary_coercions_in_one_batch_same_state() -> None:
    """Several coercions in one batch keep the whole note/diary world in parity."""
    batch = [
        {"command": "create_note", "title": ["x"], "content": False},
        {"command": "write_diary", "content": "text"},
        {"command": "create_note", "title": 0, "content": "second"},
    ]
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            seen = {}
            for path in ("sim", "run"):
                aid = _fresh(services, f"stacked-coerce-{path}")
                _drive(services, aid, path, batch)
                seen[path] = _domain_state(services, aid)
                assert len(seen[path]["notes"]) == 2
                assert seen[path]["diary"] == ["text"]
            assert seen["sim"] == seen["run"]
        finally:
            stop_services(services)
