"""Full tool-call command-set parity: the simulator accepts what the runner accepts.

agent.md (Testing rules #3) makes the simulator the contract: ``_dispatch`` must
accept exactly what production ``AgentRunner._handle_commands_in_order`` accepts,
and both must funnel through ``AppTabManager.process_tab_operations``. The sibling
parity smokes cover individual commands; this one guards the *set itself*, so a
command wired into only one path fails the suite (P0 drift).

Observed state only: assistant-outcome shapes and the presence/absence of an
"Unknown command" error — never message wording, ids or timestamps. Simulator-only
observation/control commands (context/tabs/apps/help/quit/exit) are human
affordances, not agent tool calls, so they are deliberately out of scope here.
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

FUTURE = "2099-01-01T00:00:00+00:00"

# Every command in AgentRunner._handle_commands_in_order's `recognized` set,
# including the open_app / close_tab / run aliases normalised to open/close/
# execute by core.agent.command_input.normalize_command (both paths share it).
TOOL_COMMANDS = [
    ("open", {"command": "open", "app_id": "list_directory"}),
    ("open_app", {"command": "open_app", "app_id": "list_directory"}),
    ("close", {"command": "close", "tab_id": "no-such-tab"}),
    ("close_tab", {"command": "close_tab", "tab_id": "no-such-tab"}),
    ("execute", {"command": "execute", "app_id": "list_directory", "action": {}}),
    ("run", {"command": "run", "app_id": "list_directory", "action": {}}),
    ("config", {"command": "config", "max_past_actions": 10}),
    ("create_note", {"command": "create_note", "title": "t", "content": "c"}),
    ("edit_note", {"command": "edit_note", "note_id": "missing", "content": "x"}),
    ("reset_note_lifetime", {"command": "reset_note_lifetime", "note_id": "missing"}),
    ("delete_note", {"command": "delete_note", "note_id": "missing"}),
    ("write_diary", {"command": "write_diary", "content": "x"}),
    ("list_diary", {"command": "list_diary"}),
    ("set_alarm", {"command": "set_alarm", "time": FUTURE, "message": "m"}),
    ("acknowledge_alarm", {"command": "acknowledge_alarm", "alarm_id": "missing"}),
    ("wait", {"command": "wait", "duration": 1}),
    ("wait_until", {"command": "wait_until", "time": FUTURE}),
]


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (harness artifact, see sibling files)."""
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


def _outcome_shapes(services: dict, agent_id: str) -> list[str]:
    """Kinds of assistant outcomes recorded — structure, never wording or ids."""
    shapes = []
    for row in services["past_actions_svc"].get_recent_actions(agent_id, 50):
        if row.role != "assistant":
            continue
        try:
            payload = json.loads(row.content)
        except (ValueError, TypeError):
            shapes.append("other")
            continue
        if "error" in payload:
            shapes.append("error")
        elif payload.get("success") is True:
            shapes.append("success:" + str(payload.get("type", "generic")))
        elif "status" in payload:
            shapes.append("status:" + str(payload.get("status")))
        elif "entries" in payload:
            shapes.append("entries")
        else:
            shapes.append("keys:" + ",".join(sorted(payload)))
    return shapes


@pytest.mark.parametrize("name,payload", TOOL_COMMANDS, ids=[n for n, _ in TOOL_COMMANDS])
def test_every_runner_command_is_accepted_by_both_paths(name, payload) -> None:
    """Each command the runner recognizes is also accepted by the simulator and
    leaves the same observable outcome shape on both paths (no wording asserted).
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            sim_agent = _fresh_agent(services, f"cmdset-sim-{name}")
            results = dispatch(services, sim_agent, payload)
            errors = [str(r.get("error", "")) for r in results if r.get("error")]
            assert not any("Unknown command" in e or "Nothing matched" in e for e in errors), name
            sim_out = _outcome_shapes(services, sim_agent)

            run_agent = _fresh_agent(services, f"cmdset-run-{name}")
            agent = services["agent_mgr"].get_agent(run_agent)
            _runner(services)._handle_commands_in_order(json.dumps(payload), agent, run_agent)
            run_out = _outcome_shapes(services, run_agent)

            assert sim_out == run_out, name
        finally:
            stop_services(services)


def test_embedded_multi_shortcut_object_dispatches_identically() -> None:
    """#241: an embedded block with two shortcut keys is normalized exactly once
    on both paths. Simulator used to normalize twice and execute the *second*
    shortcut, so a human rehearsing saw `wait` while production opened a tab.
    """
    text = ('thinking... {"open_app": {"app_id": "list_directory"}, '
            '"wait": {"duration": 1}} ...done')
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            sim_agent = _fresh_agent(services, "cmdset-embedded-sim")
            run_agent = _fresh_agent(services, "cmdset-embedded-run")
            install_app(services, sim_agent, "list_directory")
            install_app(services, run_agent, "list_directory")

            sim_results = dispatch(services, sim_agent, text)
            sim_commands = [r.get("command") for r in sim_results
                            if r.get("type") == "result"]
            agent = services["agent_mgr"].get_agent(run_agent)
            _, _, visible, _ = _runner(services)._handle_commands_in_order(
                text, agent, run_agent)
            run_commands = [r.get("command") for r in visible]

            assert sim_commands == ["open"]
            assert run_commands == ["open"]
            sim_tabs = [t for t in services["app_tab_mgr"].list_open_apps(sim_agent)
                        if t.app_id == "list_directory"]
            run_tabs = [t for t in services["app_tab_mgr"].list_open_apps(run_agent)
                        if t.app_id == "list_directory"]
            assert len(sim_tabs) == len(run_tabs) == 1
        finally:
            stop_services(services)


def test_unknown_command_is_cleanly_rejected_on_both_paths() -> None:
    """Parity (#580): a bogus command yields the same clean error on both paths.

    The block is consumed on the runner too, the shared ``Unknown command``
    error is surfaced in-turn and recorded as an assistant past action, and
    no raw-block ``summary="response"`` row survives on either path.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        try:
            payload = {"command": "definitely_not_a_command"}
            sim_agent = _fresh_agent(services, "cmdset-sim-unknown")
            results = dispatch(services, sim_agent, payload)
            assert any("Unknown command" in str(r.get("error", "")) for r in results)

            run_agent = _fresh_agent(services, "cmdset-run-unknown")
            agent = services["agent_mgr"].get_agent(run_agent)
            response, wait_seconds, visible, _ = _runner(services)._handle_commands_in_order(
                json.dumps(payload), agent, run_agent)
            assert wait_seconds is None
            assert [v for v in visible if v.get("command") == "error"]
            assert _outcome_shapes(services, run_agent) == _outcome_shapes(services, sim_agent)
            # The unrecognized block is consumed: nothing leaks back to the model.
            assert "definitely_not_a_command" not in response
        finally:
            stop_services(services)
