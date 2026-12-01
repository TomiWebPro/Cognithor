"""Runner <-> simulator parity: ``delete_note`` and its open note tab.

Sibling note smokes always leave the ``__note__`` tab ephemeral, so the
``close_tab`` call inside delete_note never meets a persistent tab or corrupt
stored params. Those edges live in ``runner.py:551-561`` and
``simulator.py:873-882``. This smoke observes them both at the full-turn level
(what a human actually drives) and at the command-handler level used by the
sibling parity smokes.

Observations are state we set — note existence, tab id/persistence/params and
result data shape — never rendered wording or generated ids.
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


class _CaptureEndpoint:
    """Minimal endpoint so AgentRunner.run() executes a supplied command."""

    def __init__(self, response: str):
        self.response = response
        self.tracker = self

    def chat(self, messages, **kwargs):
        return self.response, None

    def record_run(self, **kwargs):
        pass


def _runner(services: dict, response: str) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=_CaptureEndpoint(response),
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _drive(services: dict, aid: str, path: str, payload: dict, *, full_turn: bool):
    agent = services["agent_mgr"].get_agent(aid)
    raw = json.dumps(payload)
    if path == "sim":
        return dispatch(services, aid, raw)
    runner = _runner(services, raw)
    if full_turn:
        return runner.run(aid)
    return runner._handle_commands_in_order(raw, agent, aid)[2]


def _result_shape(results, note_id: str) -> tuple:
    """The bounded delete result both paths emit, independent of wrapper kind."""
    if isinstance(results, dict):  # AgentRunner.run()
        results = results.get("command_results", [])
    for r in results:
        data = r.get("data")
        if r.get("command") == "delete_note" and isinstance(data, dict):
            return (data.get("success"), data.get("type"),
                    data.get("action"), data.get("note_id") == note_id)
    raise AssertionError(f"no delete_note result in {results}")


def _seed(services: dict, aid: str, *, corrupt: bool = False) -> tuple[str, str]:
    """Create a note, sync its tab and optionally persist/corrupt that tab."""
    mgr = services["app_tab_mgr"]
    note_id = services["notes_manager"].create_note(aid, "T", "body", 5)
    mgr.get_agent_context(aid, notes_manager=services["notes_manager"])
    tabs = [t for t in mgr.list_open_apps(aid) if t.app_id == "__note__"]
    assert len(tabs) == 1
    tab = tabs[0]
    params = json.loads(tab.params) if tab.params else {}
    assert params.get("note_id") == note_id
    if corrupt:
        services["svc"].execute(
            "UPDATE agent_open_apps SET params = ? WHERE id = ?",
            ("{not-json", tab.id),
        )
    else:
        mgr.set_tab_persistence(tab.id, True, agent_id=aid)
    return note_id, tab.id


def _tab_state(services: dict, aid: str, tab_id: str) -> tuple:
    tab = services["app_tab_mgr"].get_open_app(tab_id, agent_id=aid)
    if tab is None:
        return (False, False, None)
    return (True, bool(tab.is_persistent), tab.params)


def test_full_turn_delete_note_with_persistent_tab_same_state() -> None:
    """A real turn removes the note and its tab on both dispatch paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"del-full-{path}").agent_id
                note_id, tab_id = _seed(services, aid)
                results = _drive(services, aid, path, {
                    "command": "delete_note", "note_id": note_id,
                }, full_turn=True)
                observed[path] = (
                    services["notes_manager"].get_note(note_id, aid) is None,
                    _tab_state(services, aid, tab_id),
                    _result_shape(results, note_id),
                )
            assert observed["sim"] == observed["run"]
            assert observed["run"] == (True, (False, False, None),
                                       (True, "notes", "deleted", True))
        finally:
            stop_services(services)


def test_command_level_corrupt_tab_runner_skips_the_tab() -> None:
    """The runner's delete_note guard leaves a corrupt note tab untouched."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            aid = services["agent_mgr"].create_agent(name="del-corrupt-run").agent_id
            note_id, tab_id = _seed(services, aid, corrupt=True)
            results = _drive(services, aid, "run", {
                "command": "delete_note", "note_id": note_id,
            }, full_turn=False)
            assert services["notes_manager"].get_note(note_id, aid) is None
            assert _tab_state(services, aid, tab_id) == (True, False, "{not-json")
            assert _result_shape(results, note_id) == (True, "notes", "deleted", True)
        finally:
            stop_services(services)


def test_command_level_corrupt_tab_same_outcome_on_both_paths() -> None:
    """FIXED (#294/#426): the command-handler contract agrees on a corrupt tab.

    Both paths skip the unreadable tab, delete the note and emit the same
    bounded result; the corrupt tab itself is left in place.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"del-corrupt-{path}").agent_id
                note_id, tab_id = _seed(services, aid, corrupt=True)
                try:
                    results = _drive(services, aid, path, {
                        "command": "delete_note", "note_id": note_id,
                    }, full_turn=False)
                    crashed = None
                except Exception as exc:
                    results, crashed = [], type(exc).__name__
                observed[path] = (
                    crashed,
                    services["notes_manager"].get_note(note_id, aid) is None,
                    _tab_state(services, aid, tab_id),
                    _result_shape(results, note_id) if results else None,
                )
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)


def test_full_turn_corrupt_tab_is_a_clean_error_on_both_paths() -> None:
    """FIXED (#294): a corrupt tab no longer breaks the turn on either path."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"del-full-corrupt-{path}").agent_id
                note_id, tab_id = _seed(services, aid, corrupt=True)
                try:
                    _drive(services, aid, path, {
                        "command": "delete_note", "note_id": note_id,
                    }, full_turn=True)
                    crashed = None
                except Exception as exc:
                    crashed = type(exc).__name__
                observed[path] = (
                    crashed,
                    services["notes_manager"].get_note(note_id, aid) is not None,
                    _tab_state(services, aid, tab_id),
                )
            assert observed["sim"] == observed["run"]
            # No crash; the note is deleted on both paths while the
            # unreadable tab row itself is left in place.
            assert observed["run"][0] is None
            assert observed["run"][1] is False
            assert observed["run"][2] == (True, False, "{not-json")
        finally:
            stop_services(services)
