"""State-level simulator <-> production parity gaps not covered elsewhere.

``test_core_parity.py`` holds the already-filed command-coercion drifts; this
file closes the remaining core/simulator gaps where the SAME input leaves a
different observable state (note tabs, created notes, open tabs, past-action
provenance). Per agent.md we compare state only — never error wording.

Still-open drifts are xfail with their issue number: the file passes today and
a fix flips the case to XPASS so the marker can be removed. Drifts #111 and #117
are already fixed, so their smokes are unmarked regression guards here — a
stale xfail would XPASS and let a future regression slip through the suite.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, install_app, make_services, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler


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


def _fresh_agent(services: dict, name: str) -> str:
    return services["agent_mgr"].create_agent(name=name).agent_id


def _run(services: dict, agent_id: str, raw: str):
    return _runner(services)._handle_commands_in_order(
        raw, services["agent_mgr"].get_agent(agent_id), agent_id)


def _note_tabs(services: dict, agent_id: str) -> list:
    return [t for t in services["app_tab_mgr"].list_open_apps(agent_id)
            if t.app_id == "__note__"]


def _assistant_rows(services: dict, agent_id: str) -> list:
    return [r for r in services["past_actions_svc"].get_recent_actions(agent_id, 50)
            if r.role == "assistant"]


@pytest.mark.xfail(reason="known drift #138: simulator closes all duplicate note tabs, runner only the first", strict=False)
def test_delete_note_closes_all_duplicate_tabs_both_paths() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path, drive in (("sim", dispatch), ("run", _run)):
                aid = _fresh_agent(services, f"dup-note-{path}")
                note_id = services["notes_manager"].create_note(
                    aid, title="T", content="C")
                for label in ("first", "second"):
                    services["app_tab_mgr"].open_app(
                        aid, "__note__", tab_label=label,
                        params={"note_id": note_id, "agent_id": aid},
                        is_persistent=False,
                    )
                assert len(_note_tabs(services, aid)) == 2

                command = {"command": "delete_note", "note_id": note_id}
                if path == "sim":
                    drive(services, aid, command)
                else:
                    drive(services, aid, json.dumps(command))
                observed[path] = len(_note_tabs(services, aid))
            assert observed["sim"] == observed["run"] == 0
        finally:
            stop_services(services)


def test_embedded_shortcut_and_bare_key_commands_same_state() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path, drive in (("sim", dispatch), ("run", _run)):
                aid = _fresh_agent(services, f"embedded-{path}")
                drive(services, aid,
                      'thinking {"create_note": {"title":"t","content":"c"}} done')
                drive(services, aid,
                      'thinking {command: "write_diary", content: "d"} done')
                observed[path] = (
                    len(services["notes_manager"].list_notes(aid)),
                    len(services["diary_svc"].list_entries(aid)),
                )
            assert observed["sim"] == observed["run"] == (1, 1)
        finally:
            stop_services(services)


def test_embedded_open_alias_opens_tab_in_both_paths() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path, drive in (("sim", dispatch), ("run", _run)):
                aid = _fresh_agent(services, f"embedded-alias-{path}")
                install_app(services, aid, "list_directory")
                drive(services, aid,
                      'thinking {"command":"open","app_id":"list_directory",'
                      '"params":{"path":"/tmp"}} done')
                observed[path] = len([
                    t for t in services["app_tab_mgr"].list_open_apps(aid)
                    if t.app_id == "list_directory"
                ])
            assert observed["sim"] == observed["run"] == 1
        finally:
            stop_services(services)


def test_embedded_close_alias_closes_tab_in_both_paths() -> None:
    # Issue #117: the embedded recognizer must accept the `close` alias too,
    # not just `open` — otherwise a human replaying the runner's exact model
    # text sees the tab stay open in `python main.py -s`.
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path, drive in (("sim", dispatch), ("run", _run)):
                aid = _fresh_agent(services, f"embedded-close-alias-{path}")
                install_app(services, aid, "list_directory")
                drive(services, aid,
                      'thinking {"command":"open","app_id":"list_directory",'
                      '"tab_label":"close-me","params":{"path":"/tmp"}} done')
                opened = [t for t in services["app_tab_mgr"].list_open_apps(aid)
                          if t.app_id == "list_directory" and t.tab_label == "close-me"]
                assert len(opened) == 1
                drive(services, aid,
                      'thinking {"command":"close","tab_id":"%s"} done' % opened[0].id)
                observed[path] = [
                    t for t in services["app_tab_mgr"].list_open_apps(aid)
                    if t.app_id == "list_directory" and t.tab_label == "close-me"
                ]
            assert observed["sim"] == observed["run"] == []
        finally:
            stop_services(services)


@pytest.mark.xfail(reason="known drift #164: runner tags diary past actions with app_id, simulator does not", strict=False)
def test_diary_past_actions_carry_same_provenance_both_paths() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path, drive in (("sim", dispatch), ("run", _run)):
                aid = _fresh_agent(services, f"diary-provenance-{path}")
                if path == "sim":
                    drive(services, aid, {"command": "write_diary", "content": "d"})
                    drive(services, aid, {"command": "list_diary"})
                else:
                    drive(services, aid, '{"command":"write_diary","content":"d"}')
                    drive(services, aid, '{"command":"list_diary"}')
                observed[path] = [r.app_id for r in _assistant_rows(services, aid)]
            assert observed["sim"] == observed["run"]
            assert observed["run"] == ["__diary__", "__diary__"]
        finally:
            stop_services(services)
