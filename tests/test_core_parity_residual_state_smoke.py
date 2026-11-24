"""Runner <-> simulator parity: residual command-state gaps.

agent.md (Testing rules) makes the simulator the contract: the same command
driven through ``_dispatch`` and ``AgentRunner._handle_commands_in_order`` must
leave the same observable state. Sibling smokes cover the common values of the
four command families below; this file drives the *adjacent* inputs those
parametrizations miss:

* set_alarm's full success outcome (the echoed ``time``) for non-canonical ISO
  forms plus the exact clamp boundary of a coerced container message;
* wait_until's falsy non-string ``time`` values (the missing-time branch);
* truthy-container note titles and boolean note/diary content;
* the one runner command name with no single-slash probe (``/config``).

We compare stored rows / parsed assistant outcomes / stored config — never the
wording of a rendered message. No product code is changed here.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, stop_services
from core.agent.runner import AgentRunner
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


def _drive(services: dict, agent_id: str, path: str, payload: dict) -> None:
    if path == "sim":
        dispatch(services, agent_id, payload)
    else:
        agent = services["agent_mgr"].get_agent(agent_id)
        _runner(services)._handle_commands_in_order(json.dumps(payload), agent, agent_id)


def _fresh_agent(services: dict, name: str) -> str:
    return services["agent_mgr"].create_agent(name=name).agent_id


def _assistant_outcomes(services: dict, agent_id: str) -> list[dict]:
    """Parsed assistant past-action payloads (user rows are path-specific noise)."""
    outcomes = []
    for row in services["past_actions_svc"].get_recent_actions(agent_id, 50):
        if row.role != "assistant":
            continue
        try:
            outcomes.append(json.loads(row.content))
        except (ValueError, TypeError):
            outcomes.append(row.content)
    return outcomes


def _without_generated_ids(outcomes: list[dict]) -> list[dict]:
    """Drop generated alarm/note ids; keep the state the caller controls."""
    return [
        {k: v for k, v in o.items() if k not in ("alarm_id", "note_id")}
        if isinstance(o, dict) else o
        for o in outcomes
    ]


def _alarm_rows(services: dict, agent_id: str) -> list[tuple]:
    return [
        (a["alarm_time"], a["time_type"], a["message"])
        for a in services["alarm_svc"].list_alarms(agent_id)
    ]


@pytest.mark.parametrize("time_value", [
    FUTURE,                         # canonical control
    "2099-01-01T00:00:00",          # naive ISO
    "2099-01-01",                   # date only
    "2099-01-01T00:00:00+05:30",    # non-UTC offset
])
def test_set_alarm_success_outcome_same_full_payload(time_value: str) -> None:
    """The echoed ``time`` in a successful outcome must match across paths.

    Sibling clamp tests compare only the message; the ``time`` field is where a
    path-local coercion would silently diverge even though both paths share the
    normalizer today.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"outcome-{path}")
                _drive(services, aid, path, {
                    "command": "set_alarm", "time": time_value, "message": "m",
                })
                outcomes = _without_generated_ids(_assistant_outcomes(services, aid))
                observed[path] = (_alarm_rows(services, aid), outcomes)
                assert len(outcomes) == 1
                assert outcomes[0]["success"] is True
                assert outcomes[0]["time"] == time_value
                assert outcomes[0]["message"] == "m"
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)


@pytest.mark.parametrize("inner_len", [495, 496, 497])
def test_set_alarm_container_message_clamp_boundary_same(inner_len: int) -> None:
    """Clamp a *coerced container* message at the exact boundary on both paths.

    Raw-string tests already pin 499/500/501. A container exercises the
    "coerce then clamp" order: ``str(["z" * n])`` is ``n + 4`` chars, so these
    inputs land at 499, 500 and 501 after coercion.
    """
    message = ["z" * inner_len]
    expected = str(message)[:500]
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"container-clamp-{path}")
                _drive(services, aid, path, {
                    "command": "set_alarm", "time": FUTURE, "message": message,
                })
                outcomes = _without_generated_ids(_assistant_outcomes(services, aid))
                observed[path] = (_alarm_rows(services, aid), outcomes)
            assert observed["sim"] == observed["run"]
            assert observed["run"][0][0][2] == expected
            assert observed["run"][1][0]["message"] == expected
            assert len(expected) == min(len(str(message)), 500)
        finally:
            stop_services(services)


@pytest.mark.parametrize("time_value", [None, 0, False, [], {}])
def test_wait_until_falsy_time_same_missing_time_outcome(time_value) -> None:
    """A falsy non-string wait_until time takes the same missing-time branch."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"wuntil-falsy-{path}")
                _drive(services, aid, path, {
                    "command": "wait_until", "time": time_value,
                })
                outcomes = _assistant_outcomes(services, aid)
                observed[path] = (outcomes, len(_alarm_rows(services, aid)))
                assert len(outcomes) == 1
                assert "error" in outcomes[0]
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)


@pytest.mark.parametrize("title", [["x"], {"a": 1}])
def test_truthy_container_note_title_same_stored_state(title) -> None:
    """A truthy container title is str-coerced to the same stored note/tab."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"title-container-{path}")
                _drive(services, aid, path, {
                    "command": "create_note", "title": title, "content": "body",
                })
                notes = services["notes_manager"].list_notes(aid)
                note_tabs = [
                    t.tab_label for t in services["app_tab_mgr"].list_open_apps(aid)
                    if t.app_id == "__note__"
                ]
                observed[path] = (
                    [(n["title"], n["content"]) for n in notes], note_tabs,
                )
                assert len(notes) == 1
                assert notes[0]["title"] == str(title)
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)


@pytest.mark.parametrize("content", [True, False])
def test_bool_note_and_diary_content_same_stored_state(content) -> None:
    """Boolean content is str-coerced to the same stored body on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"bool-content-{path}")
                note_id = services["notes_manager"].create_note(aid, "T", "orig", 3)
                _drive(services, aid, path, {
                    "command": "edit_note", "note_id": note_id, "content": content,
                })
                _drive(services, aid, path, {
                    "command": "write_diary", "content": content,
                })
                note = services["notes_manager"].get_note(note_id, aid)
                diary = [e.content for e in services["diary_svc"].list_entries(aid)]
                observed[path] = (note["content"], diary)
                assert note["content"] == str(content)
                assert diary == [str(content)]
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)


def test_single_slash_config_inert_same_config_state() -> None:
    """``/config`` (the only unprobed runner name) stays inert on both paths.

    The known #110 trace drift (an extra "Unknown command" past action on the
    simulator side) is deliberately excluded: we compare stored config only.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = _fresh_agent(services, f"slash-config-{path}")
                services["agent_mgr"].update_agent(
                    aid, agent_can_change_max_past_actions=True)
                before = services["agent_mgr"].get_agent(aid).max_past_actions
                _drive(services, aid, path, {
                    "command": "/config", "max_past_actions": 42,
                })
                after = services["agent_mgr"].get_agent(aid).max_past_actions
                observed[path] = (before, after)
            assert observed["sim"] == observed["run"]
            assert observed["run"][0] == observed["run"][1]
        finally:
            stop_services(services)
