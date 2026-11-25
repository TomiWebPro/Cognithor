"""core/app/app_manager.py tab ops: label-driven execute and persistence toggles.

Sibling tab smokes cover single-tab loops, distinct labels and the label cap at
the direct ``open_app`` / render choke points. This file closes the gap a human
actually walks through:

* two tabs of the same app with the *same* label — execute-by-label must update
  the first-opened tab, identically on the simulator and runner paths;
* an over-long tab label submitted through the open/execute loop — open caps it,
  executing by the raw label matches nothing, executing by the capped label
  updates the tab;
* promoting then demoting a tab flips the rendered close affordance, since
  ``set_tab_persistence`` drops the render cache.

Per the file-search baseline, ``open`` is asserted for status + app_id/tab_id
only; tab listing data is asserted on stored rows and on the ``execute`` result.
Observations are state we supplied — stored labels, tab params and the
``{close_tab:...}`` protocol token — never rendered wording.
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

APP = "list_directory"
OVERLONG = "L" * 121
CAPPED = "L" * 105 + "... [truncated]"  # _cap_tab_label: 120 - len(suffix)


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
        endpoint_mgr=None,
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _data(returned, command: str) -> dict:
    """Read a command result on either path (sim results carry type=result,
    the runner's visible_results do not)."""
    if isinstance(returned, tuple):
        returned = returned[2]
    for r in returned:
        if r.get("command") == command and isinstance(r.get("data"), dict):
            return r["data"]
    raise AssertionError(f"no result for {command!r} in {returned!r}")


def _drive(services: dict, aid: str, path: str, payload: dict):
    if path == "sim":
        return dispatch(services, aid, payload)
    agent = services["agent_mgr"].get_agent(aid)
    return _runner(services)._handle_commands_in_order(
        json.dumps(payload), agent, aid)


def _tab_params(services: dict, aid: str, tab_id: str) -> dict:
    record = services["app_tab_mgr"].get_open_app(tab_id, agent_id=aid)
    return json.loads(record.params) if record.params else {}


def _work(tmp: Path) -> Path:
    work = tmp / "work"
    work.mkdir()
    (work / "a.txt").write_text("alpha")
    (work / "b.txt").write_text("beta")
    return work


def test_duplicate_label_execute_updates_first_tab_on_both_paths() -> None:
    """Two same-label tabs: one execute updates only the first-opened tab."""
    with tempfile.TemporaryDirectory() as tmp:
        work = _work(Path(tmp))
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"dup-label-{path}").agent_id
                install_app(services, aid, APP)
                tab_ids = []
                for sub in ("a", "b"):
                    subdir = work / sub
                    subdir.mkdir(exist_ok=True)
                    opened = _data(_drive(services, aid, path, {
                        "command": "open", "app_id": APP, "tab_label": "Dup",
                        "params": {"path": str(subdir)},
                    }), "open")
                    assert opened["status"] == "opened"
                    assert opened["app_id"] == APP
                    tab_ids.append(opened["tab_id"])

                executed = _data(_drive(services, aid, path, {
                    "command": "execute", "app_id": APP, "tab_label": "Dup",
                    "action": {"path": str(work)},
                }), "execute")
                assert executed["success"] is True
                observed[path] = tuple(
                    "result" in _tab_params(services, aid, tid) for tid in tab_ids
                )
            assert observed["sim"] == observed["run"]
            assert observed["run"] == (True, False)
        finally:
            stop_services(services)


def test_overlong_label_open_caps_and_execute_by_capped_label() -> None:
    """The open/execute loop uses the capped label, not the raw model label."""
    with tempfile.TemporaryDirectory() as tmp:
        work = _work(Path(tmp))
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                aid = services["agent_mgr"].create_agent(
                    name=f"long-label-{path}").agent_id
                install_app(services, aid, APP)
                opened = _data(_drive(services, aid, path, {
                    "command": "open", "app_id": APP, "tab_label": OVERLONG,
                    "params": {"path": str(work)},
                }), "open")
                assert opened["status"] == "opened"
                assert opened["app_id"] == APP

                tid = opened["tab_id"]
                record = services["app_tab_mgr"].get_open_app(tid, agent_id=aid)
                stored_label = record.tab_label

                # raw label matches no stored tab -> no result written
                _drive(services, aid, path, {
                    "command": "execute", "app_id": APP, "tab_label": OVERLONG,
                    "action": {"path": str(work)},
                })
                after_raw = "result" in _tab_params(services, aid, tid)

                # the capped label is what was stored -> result written
                _drive(services, aid, path, {
                    "command": "execute", "app_id": APP, "tab_label": CAPPED,
                    "action": {"path": str(work)},
                })
                after_capped = "result" in _tab_params(services, aid, tid)

                observed[path] = (stored_label, after_raw, after_capped)
            assert observed["sim"] == observed["run"]
            assert observed["run"] == (CAPPED, False, True)
        finally:
            stop_services(services)


def test_persistence_toggle_flips_close_affordance() -> None:
    """Promote/demote toggles the close affordance and stored interface text."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, APP)
            mgr = services["app_tab_mgr"]
            tab_id, _ = mgr.open_app(aid, APP, params={"path": str(tmp)})
            token = f'{{close_tab:"{tab_id}"}}'

            ephemeral = mgr.refresh_interface(tab_id, agent_id=aid)
            assert token in ephemeral
            assert mgr.get_open_app(tab_id, agent_id=aid).interface_text is None

            mgr.set_tab_persistence(tab_id, True, agent_id=aid)
            promoted = mgr.refresh_interface(tab_id, agent_id=aid)
            assert token not in promoted
            assert mgr.get_open_app(tab_id, agent_id=aid).interface_text is not None

            mgr.set_tab_persistence(tab_id, False, agent_id=aid)
            demoted = mgr.refresh_interface(tab_id, agent_id=aid)
            assert token in demoted
            assert mgr.close_tab(tab_id, agent_id=aid) is True
        finally:
            stop_services(services)
