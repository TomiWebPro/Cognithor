"""Tab ops: open -> execute -> close -> reopen through both dispatch paths.

The tab-op siblings pin individual manager methods and a single open/close.
This one protects the full human protocol loop: a tab is opened with a custom
label, executed, closed, then reopened with the same label. A clean close error
is the error path. Both the simulator ``_dispatch`` and the production
``AgentRunner`` command layer must converge on the same tab state, and the new
tab must be a fresh record (not a resurrected interface from the closed one).

Observations are tab ids/labels/params we supplied and result shapes — never
rendered interface wording.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import (
    check_manifest,
    dispatch,
    install_app,
    make_services,
    result_of,
    stop_services,
)
from core.agent.runner import AgentRunner
from log_service import DbLogHandler

APP = "list_directory"
LABEL = "Cycle"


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
        endpoint_mgr=None,  # _handle_commands_in_order never calls the LLM
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _drive(services: dict, aid: str, path: str, payload: dict) -> list[dict]:
    if path == "sim":
        return dispatch(services, aid, payload)
    agent = services["agent_mgr"].get_agent(aid)
    return _runner(services)._handle_commands_in_order(json.dumps(payload), agent, aid)


def _ephemeral(services: dict, aid: str) -> list:
    return [
        t for t in services["app_tab_mgr"].list_open_apps(aid)
        if not t.is_persistent
    ]


def _params(tab) -> dict:
    """Stored params minus the per-agent id, which differs by construction."""
    params = json.loads(tab.params) if tab.params else {}
    params.pop("agent_id", None)
    return params


def test_open_execute_close_reopen_cycle_same_on_both_paths() -> None:
    assert check_manifest(APP) == []
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = tmp / "work"
        work.mkdir()
        (work / "a.txt").write_text("alpha")
        (work / "b.txt").write_text("beta")

        services, _ = make_services(tmp)
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"tab-cycle-{path}").agent_id
                install_app(services, aid, APP)

                opened = _drive(services, aid, path, {
                    "command": "open", "app_id": APP, "tab_label": LABEL,
                    "params": {"path": str(work)},
                })
                first = _ephemeral(services, aid)
                assert len(first) == 1  # protocol loop: open adds exactly one tab

                executed = _drive(services, aid, path, {
                    "command": "execute", "app_id": APP,
                    "action": {"path": str(work)},
                })
                # The listing appears on execute, never on the open result.
                if path == "sim":
                    data = result_of(opened, "open")
                    assert data["status"] == "opened" and data["app_id"] == APP
                    executed_data = result_of(executed, "execute")
                    assert sorted(e["name"] for e in executed_data["entries"]) == [
                        "a.txt", "b.txt"]

                _drive(services, aid, path, {
                    "command": "close", "tab_id": first[0].id,
                })
                after_close = _ephemeral(services, aid)

                _drive(services, aid, path, {
                    "command": "open", "app_id": APP, "tab_label": LABEL,
                    "params": {"path": str(work)},
                })
                second = _ephemeral(services, aid)

                observed[path] = (
                    len(first), len(after_close), len(second),
                    [(t.app_id, t.tab_label, _params(t)) for t in second],
                    first[0].id != second[0].id,  # fresh record, not a resurrection
                )

            assert observed["sim"] == observed["run"]
            assert observed["run"] == (
                1, 0, 1, [(APP, LABEL, {"path": str(work)})], True)
        finally:
            stop_services(services)


def test_close_unknown_tab_is_a_clean_error() -> None:
    """The error path changes no tab state on the simulator path."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            before = [t.id for t in _ephemeral(services, agent_id)]
            results = dispatch(services, agent_id, {
                "command": "close", "tab_id": "no-such-tab",
            })
            assert any(
                isinstance(r.get("data"), dict) and "error" in r["data"]
                for r in results
            )
            assert [t.id for t in _ephemeral(services, agent_id)] == before
        finally:
            stop_services(services)
