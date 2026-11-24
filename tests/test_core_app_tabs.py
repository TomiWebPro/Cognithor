"""core/app/app_manager.py tab-operation smokes.

One protocol loop (open -> execute -> see -> close) plus the clean error
paths, driven through tests/app_check.py so both the dispatch simulator path
and AppTabManager itself are exercised. Per the known baseline, an open
result is checked for status/app_id/tab_id only — matches are asserted on the
execute result, never on the open interface ("Not executed yet").
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, stop_services

APP = "list_directory"


def _tabs(services: dict, agent_id: str) -> list[dict]:
    return next(
        r["data"] for r in dispatch(services, agent_id, {"command": "tabs"})
        if r.get("command") == "tabs"
    )


def _work_dir(tmp: Path) -> Path:
    work = tmp / "work"
    work.mkdir(exist_ok=True)
    (work / "a.txt").write_text("alpha")
    return work


def test_open_execute_close_protocol_loop() -> None:
    assert check_manifest(APP) == []
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = _work_dir(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, APP)

            opened = next(
                r["data"] for r in dispatch(services, agent_id, {
                    "command": "open", "app_id": APP, "params": {"path": str(work)},
                }) if r.get("command") == "open"
            )
            assert opened["status"] == "opened"
            assert opened["app_id"] == APP
            assert opened["tab_id"]
            assert any(t["tab_id"] == opened["tab_id"] for t in _tabs(services, agent_id))

            # Matches live on the execute result, not on the open interface.
            executed = next(
                r["data"] for r in dispatch(services, agent_id, {
                    "command": "execute", "app_id": APP, "action": {"path": str(work)},
                }) if r.get("command") == "execute"
            )
            assert executed["success"] is True
            assert [e["name"] for e in executed["entries"]] == ["a.txt"]

            closed = next(
                r["data"] for r in dispatch(services, agent_id, {
                    "command": "close", "tab_id": opened["tab_id"],
                }) if r.get("command") == "close"
            )
            assert closed["status"] == "closed"
            assert all(t["tab_id"] != opened["tab_id"] for t in _tabs(services, agent_id))
        finally:
            stop_services(services)


def test_clean_errors_for_missing_foreign_and_persistent_tabs() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = _work_dir(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, APP)

            missing = _tabs_closest(dispatch(services, agent_id, {
                "command": "close", "tab_id": "no-such-tab",
            }))
            assert "error" in missing

            # A tab owned by another agent is indistinguishable from unknown.
            other = services["agent_mgr"].create_agent(name="tab-owner-other").agent_id
            install_app(services, other, APP)
            foreign_open = next(
                r["data"] for r in dispatch(services, other, {
                    "command": "open", "app_id": APP, "params": {"path": str(work)},
                }) if r.get("command") == "open"
            )
            foreign = _tabs_closest(dispatch(services, agent_id, {
                "command": "close", "tab_id": foreign_open["tab_id"],
            }))
            assert "error" in foreign

            # System tabs are persistent and cannot be closed through the loop.
            persistent = next(t for t in _tabs(services, agent_id) if t["is_persistent"])
            denied = _tabs_closest(dispatch(services, agent_id, {
                "command": "close", "tab_id": persistent["tab_id"],
            }))
            assert "error" in denied
        finally:
            stop_services(services)


def test_process_tab_operations_opens_and_updates_tabs() -> None:
    """App-emitted tab ops funnel through the same AppTabManager choke point."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = _work_dir(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, APP)
            mgr = services["app_tab_mgr"]
            before = len(_tabs(services, agent_id))

            mgr.process_tab_operations({
                "_open_tabs": [{
                    "app_id": APP, "tab_label": "FromOp",
                    "params": {"path": str(work)},
                }],
            }, agent_id)
            after_open = _tabs(services, agent_id)
            assert len(after_open) == before + 1
            new_tab = next(t for t in after_open if t["tab_label"] == "FromOp")
            assert new_tab["app_id"] == APP

            mgr.process_tab_operations({
                "_update_tabs": [{
                    "app_id": APP, "tab_label": "FromOp",
                    "params": {"path": str(work), "marker": "updated"},
                }],
            }, agent_id)
            record = mgr.get_open_app(new_tab["tab_id"], agent_id=agent_id)
            assert json.loads(record.params)["marker"] == "updated"
            # Ephemeral tab text lives in the render cache, not the DB record.
            rendered = mgr.refresh_interface(new_tab["tab_id"], agent_id=agent_id)
            assert rendered and str(work) in rendered
        finally:
            stop_services(services)


def test_app_emitted_tab_ops_target_labeled_tabs_only() -> None:
    """App-emitted _open_tabs/_update_tabs must create and target tabs by label.

    Both the runner and simulator funnel handler results through
    AppTabManager.process_tab_operations; a labeled update must reach only its
    own tab and leave a sibling tab of the same app untouched.
    """
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = _work_dir(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, APP)
            mgr = services["app_tab_mgr"]

            mgr.process_tab_operations({
                "_open_tabs": [
                    {"app_id": APP, "tab_label": "Alpha", "params": {"path": str(work)}},
                    {"app_id": APP, "tab_label": "Beta", "params": {"path": str(work)}},
                ],
            }, agent_id)
            tabs = {
                t.tab_label: t for t in mgr.list_open_apps(agent_id) if t.app_id == APP
            }
            assert set(tabs) == {"Alpha", "Beta"}

            mgr.process_tab_operations({
                "_update_tabs": [{
                    "app_id": APP, "tab_label": "Beta",
                    "params": {"path": str(work), "marker": "only-beta"},
                }],
            }, agent_id)
            beta = json.loads(mgr.get_open_app(tabs["Beta"].id, agent_id=agent_id).params)
            alpha = json.loads(mgr.get_open_app(tabs["Alpha"].id, agent_id=agent_id).params)
            assert beta["marker"] == "only-beta"
            assert "marker" not in alpha
        finally:
            stop_services(services)


def _tabs_closest(results: list[dict]) -> dict:
    """Pull the data payload of the first close result (ok or error)."""
    return next(r["data"] for r in results if r.get("command") == "close")
