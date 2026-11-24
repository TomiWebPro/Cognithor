"""core/agent/runner.py <-> sim_agent_service/simulator.py parity smokes.

agent.md (Testing rules) makes the simulator the contract: the same command
driven through ``_dispatch`` and through ``AgentRunner._handle_commands_in_order``
must leave the same observable state. These smokes drive BOTH paths against
clean agents and compare state (never wording).

Fixed drifts are real regression guards, not xfails: the set_alarm message
clamp (#102) runs unmarked, so a future regression fails the suite. Leading
slashes (#110) and a default reset_note_lifetime cap (#112) would need symmetric
core+simulator changes; core is frozen, so the tests assert the true shared
behaviour: main's runner ignores slash-prefixed names and requires an explicit
cap, and the simulator matches it.

Drifts still filed by the auditor and owned by the fix department (#155
missing-time past action, #118 note/diary coercion, #137 max_interactions
coercion) keep their assertions but are marked xfail with the issue number: the
file passes today, and a fix flips each case to XPASS so the marker can be
removed in turn. #148 (non-string message coercion) is fixed sim-side and runs
unmarked here; test_core_parity_message_coercion.py guards it too.

All comparisons are on state we set (stored alarm/diary/note rows, outcome
payloads), never on the wording of a message.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
from core.agent.runner import AgentRunner

FUTURE = "2099-01-01T00:00:00+00:00"


def _runner(services: dict) -> AgentRunner:
    """Build a production runner over the same service stack the sim uses."""
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=None,  # _handle_commands_in_order never calls the LLM
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _fresh_agent(services: dict, name: str) -> str:
    return services["agent_mgr"].create_agent(name=name).agent_id


def _sim(services: dict, agent_id: str, command: dict):
    from app_check import dispatch

    return dispatch(services, agent_id, command)


def _run(services: dict, agent_id: str, command: dict):
    agent = services["agent_mgr"].get_agent(agent_id)
    return _runner(services)._handle_commands_in_order(json.dumps(command), agent, agent_id)


def _alarm_messages(services: dict, agent_id: str) -> list[str]:
    return [a["message"] for a in services["alarm_svc"].list_alarms(agent_id)]


def _assistant_actions(services: dict, agent_id: str) -> list[str]:
    rows = services["past_actions_svc"].get_recent_actions(agent_id, 50)
    return [r.content for r in rows if r.role == "assistant"]


def _assistant_alarm_message_lengths(services: dict, agent_id: str) -> list[int]:
    """Lengths of the clamped message echoed in structured command outcomes."""
    lengths = []
    for r in services["past_actions_svc"].get_recent_actions(agent_id, 50):
        if r.role != "assistant":
            continue
        try:
            payload = json.loads(r.content)
        except (ValueError, TypeError):
            continue
        message = payload.get("message")
        if isinstance(message, str):
            lengths.append(len(message))
    return lengths


def _diary_contents(services: dict, agent_id: str) -> list[str]:
    return [e.content for e in services["diary_svc"].list_entries(agent_id)]


def _wait_observed(results) -> bool:
    """True if a wait actually executed (simulator result or runner wait value)."""
    if isinstance(results, list):
        return any(r.get("command") == "wait" or r.get("data", {}).get("status") == "finished_waiting"
                   for r in results)
    # runner returns (response, wait_seconds, visible_results, result_only)
    return results[1] is not None


def test_set_alarm_normal_message_same_state() -> None:
    """Control case: an ordinary string message must persist identically."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path, drive in (("sim", _sim), ("run", _run)):
                aid = _fresh_agent(services, f"parity-alarm-{path}")
                drive(services, aid, {
                    "command": "set_alarm", "time": FUTURE, "message": "check-in",
                })
                observed[path] = _alarm_messages(services, aid)
            assert observed["sim"] == observed["run"] == ["check-in"]
        finally:
            stop_services(services)


@pytest.mark.parametrize("raw_len, stored_len", [(499, 499), (500, 500), (501, 500)])
def test_set_alarm_message_clamp_same_state(raw_len, stored_len) -> None:
    """Fixed drift #102: both paths clamp a long alarm message identically.

    Observe stored state only — the alarm row and the length echoed in the
    structured outcome — never the wording of a result.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path, drive in (("sim", _sim), ("run", _run)):
                aid = _fresh_agent(services, f"parity-clamp-{path}")
                drive(services, aid, {
                    "command": "set_alarm", "time": FUTURE, "message": "x" * raw_len,
                })
                observed[path] = (
                    [len(m) for m in _alarm_messages(services, aid)],
                    _assistant_alarm_message_lengths(services, aid),
                )
            assert observed["sim"] == observed["run"]
            assert observed["run"] == ([stored_len], [stored_len])
        finally:
            stop_services(services)


def test_command_alias_and_shortcut_key_same_state() -> None:
    """Shared input normalizations must be accepted identically on both paths.

    agent.md rule 3: ``_dispatch`` accepts exactly what the runner accepts.
    A command alias (``open_app``/``close_tab``) and a shortcut-key object
    (``{"open_app": {...}}``) are normalized by shared helpers; a human driving
    either form must see the same app-tab state regardless of path.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path, drive in (("sim", _sim), ("run", _run)):
                aid = _fresh_agent(services, f"parity-normalize-{path}")
                install_app(services, aid, "list_directory")
                mgr = services["app_tab_mgr"]

                drive(services, aid, {
                    "command": "open_app", "app_id": "list_directory",
                    "params": {"path": str(tmp)},
                })
                opened = [t.app_id for t in mgr.list_open_apps(aid) if not t.is_persistent]
                tab = next(t for t in mgr.list_open_apps(aid) if t.app_id == "list_directory")
                drive(services, aid, {"command": "close_tab", "tab_id": tab.id})
                closed = [t.app_id for t in mgr.list_open_apps(aid) if not t.is_persistent]

                drive(services, aid, {
                    "open_app": {"app_id": "list_directory", "params": {"path": str(tmp)}},
                })
                shortcut = [t.app_id for t in mgr.list_open_apps(aid) if not t.is_persistent]

                observed[path] = (opened, closed, shortcut, len(_assistant_actions(services, aid)))
            assert observed["sim"] == observed["run"]
            assert observed["sim"] == (["list_directory"], [], ["list_directory"], 3)
        finally:
            stop_services(services)


def test_set_alarm_message_nonstring_survives_both_paths() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path, drive in (("sim", _sim), ("run", _run)):
                aid = _fresh_agent(services, f"parity-msgtype-{path}")
                drive(services, aid, {
                    "command": "set_alarm", "time": FUTURE, "message": {"note": "x"},
                })
                observed[path] = _alarm_messages(services, aid)
            assert observed["sim"] == observed["run"] == ["{'note': 'x'}"]
        finally:
            stop_services(services)


@pytest.mark.xfail(reason="known drift #155: simulator omits the assistant past action for set_alarm with missing time", strict=False)
def test_set_alarm_missing_time_records_same_past_action() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path, drive in (("sim", _sim), ("run", _run)):
                aid = _fresh_agent(services, f"parity-notime-{path}")
                drive(services, aid, {"command": "set_alarm"})
                observed[path] = _assistant_actions(services, aid)
            assert observed["sim"] == observed["run"]
            assert len(observed["run"]) == 1
        finally:
            stop_services(services)


def test_leading_slash_command_is_inert_on_both_paths() -> None:
    """Frozen core: a slash-prefixed name executes on neither path.

    Main's normalize_command does not strip slashes and core/ is frozen, so the
    simulator matches the runner: no wait, and no domain state created. The
    simulator still reports the unknown name to the human (the runner leaves it
    in its response), which is the accepted control difference.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path, drive in (("sim", _sim), ("run", _run)):
                aid = _fresh_agent(services, f"parity-slash-{path}")
                results = drive(services, aid, {"command": "/wait", "duration": 0.25})
                observed[path] = (
                    _wait_observed(results),
                    len(services["alarm_svc"].list_alarms(aid)),
                )
                if path == "sim":
                    assert any("Unknown command" in str(r.get("error", ""))
                               for r in results if isinstance(r, dict))
            assert observed["sim"] == observed["run"] == (False, 0)
        finally:
            stop_services(services)


def test_leading_slash_command_leaves_no_alarm_state_on_both_paths() -> None:
    """A human typing '/set_alarm' gets no alarm on either path with frozen core.

    Compare only owned state we supplied (stored alarm rows).
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path, drive in (("sim", _sim), ("run", _run)):
                aid = _fresh_agent(services, f"parity-slash-alarm-{path}")
                drive(services, aid, {
                    "command": "/set_alarm", "time": FUTURE,
                    "message": "slash-marker", "time_type": "agent",
                })
                observed[path] = [
                    (a["message"], a["time_type"])
                    for a in services["alarm_svc"].list_alarms(aid)
                ]
            assert observed["sim"] == observed["run"] == []
        finally:
            stop_services(services)


def test_write_diary_nonstr_content_same_state() -> None:
    """Control case: a numeric content value is stored the same on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path, drive in (("sim", _sim), ("run", _run)):
                aid = _fresh_agent(services, f"parity-diary-{path}")
                drive(services, aid, {"command": "write_diary", "content": 12345})
                observed[path] = _diary_contents(services, aid)
            assert observed["sim"] == observed["run"] == ["12345"]
        finally:
            stop_services(services)


@pytest.mark.xfail(reason="known drift #118: simulator appends an empty diary entry when content is absent; runner skips it", strict=False)
def test_write_diary_missing_content_same_state() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path, drive in (("sim", _sim), ("run", _run)):
                aid = _fresh_agent(services, f"parity-diarynone-{path}")
                drive(services, aid, {"command": "write_diary"})
                observed[path] = _diary_contents(services, aid)
            assert observed["sim"] == observed["run"] == []
        finally:
            stop_services(services)


@pytest.mark.xfail(reason="known drift #118: non-string create_note values crash the simulator but are coerced by the runner", strict=False)
def test_create_note_nonstr_values_survive_both_paths() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path, drive in (("sim", _sim), ("run", _run)):
                aid = _fresh_agent(services, f"parity-note-{path}")
                drive(services, aid, {
                    "command": "create_note", "title": 42, "content": ["a", "b"],
                })
                tabs = services["app_tab_mgr"].list_open_apps(aid)
                observed[path] = [t.tab_label for t in tabs if t.app_id == "__note__"]
            assert observed["sim"] == observed["run"] == ["42"]
        finally:
            stop_services(services)


@pytest.mark.parametrize("raw, expected", [(None, 10), (7.9, 7)])
@pytest.mark.xfail(reason="known drift #137: simulator passes raw max_interactions where runner int-coerces (fallback 10)", strict=False)
def test_create_note_max_interactions_coerced_same_state(raw, expected) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path, drive in (("sim", _sim), ("run", _run)):
                aid = _fresh_agent(services, f"parity-maxint-{path}")
                drive(services, aid, {
                    "command": "create_note", "title": "T", "content": "C",
                    "max_interactions": raw,
                })
                rows = services["notes_manager"].list_notes(aid)
                observed[path] = [r["max_interactions"] for r in rows]
            assert observed["sim"] == observed["run"]
            assert observed["run"] == [expected]
        finally:
            stop_services(services)


def test_reset_note_lifetime_missing_max_interactions_same_state() -> None:
    """Frozen core: a missing max_interactions resets nothing on either path.

    #112's shared default would need a core+simulator symmetric change; main's
    runner ignores the command when the cap is absent, so the simulator does too.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path, drive in (("sim", _sim), ("run", _run)):
                aid = _fresh_agent(services, f"parity-resetlife-{path}")
                note_id = services["notes_manager"].create_note(
                    aid, title="T", content="C", max_interactions=3,
                )
                drive(services, aid, {
                    "command": "reset_note_lifetime", "note_id": note_id,
                })
                rows = services["notes_manager"].list_notes(aid)
                observed[path] = [r["max_interactions"] for r in rows]
            assert observed["sim"] == observed["run"]
            assert observed["run"] == [3]
        finally:
            stop_services(services)


@pytest.mark.xfail(reason="known drift #118: simulator stores raw falsy title/content where runner str-coerces to empty", strict=False)
def test_create_note_falsy_values_same_state() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path, drive in (("sim", _sim), ("run", _run)):
                aid = _fresh_agent(services, f"parity-falsy-{path}")
                drive(services, aid, {
                    "command": "create_note", "title": None, "content": 0,
                })
                rows = services["notes_manager"].list_notes(aid)
                observed[path] = [(r["title"], r["content"]) for r in rows]
            assert observed["sim"] == observed["run"]
            assert observed["run"] == [("", "")]
        finally:
            stop_services(services)


def test_edit_note_title_only_noop_same_state() -> None:
    """Fixed #127: a missing content leaves title AND body untouched on both paths.

    Observed state only: the stored note row. A title-only edit is the inverse
    of the #118 coercion cases — both paths must decline it identically.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path, drive in (("sim", _sim), ("run", _run)):
                aid = _fresh_agent(services, f"parity-edit-title-{path}")
                note_id = services["notes_manager"].create_note(
                    aid, title="Original", content="body",
                )
                drive(services, aid, {
                    "command": "edit_note", "note_id": note_id, "title": "New",
                })
                note = services["notes_manager"].get_note(note_id, aid)
                observed[path] = (note["title"], note["content"])
            assert observed["sim"] == observed["run"] == ("Original", "body")
        finally:
            stop_services(services)


@pytest.mark.xfail(reason="known drift #118: simulator forwards raw non-string edit_note content where runner str-coerces", strict=False)
def test_edit_note_nonstr_content_same_state() -> None:
    """#118 reaches edit_note too: non-string content must coerce identically."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path, drive in (("sim", _sim), ("run", _run)):
                aid = _fresh_agent(services, f"parity-edit-cast-{path}")
                note_id = services["notes_manager"].create_note(
                    aid, title="T", content="before",
                )
                drive(services, aid, {
                    "command": "edit_note", "note_id": note_id,
                    "content": ["a", "b"],
                })
                observed[path] = services["notes_manager"].get_note(
                    note_id, aid)["content"]
            assert observed["sim"] == observed["run"] == "['a', 'b']"
        finally:
            stop_services(services)
