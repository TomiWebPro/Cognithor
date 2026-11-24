"""Tab ops: app-emitted _update_tabs is an unguarded write path.

The sibling tab-op smokes pin open/close scoping and the forged-key stripping
that ``open_app`` and app-emitted ``_open_tabs`` apply. ``process_tab_operations``
also accepts ``_update_tabs`` (app_manager.py:915-923), which reaches
``update_tab_params``' blind ``merged.update(params)`` (app_manager.py:1293)
with no sanitizer and no error boundary. This smoke observes that path with a
real app tab plus duplicate labels and two agents sharing a label.

Observations are state we control — stored tab params, owner ids, tab sets and
one real open/execute/error loop through the simulator dispatch — never
rendered wording. Two product bugs are recorded as non-strict xfails and
reported; no product code is touched.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import (
    check_manifest, dispatch, install_app, make_services, result_of, stop_services,
)
from log_service import DbLogHandler

APP = "list_directory"

FORGED = {"agent_id": "FORGED", "_app_config": {"evil": True}, "marker": "v2"}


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


def _stored_params(services: dict, agent_id: str, tab_id: str) -> dict:
    record = services["app_tab_mgr"].get_open_app(tab_id, agent_id=agent_id)
    assert record is not None
    return json.loads(record.params)


def _open_tab(services: dict, agent_id: str, label: str, marker: str) -> str:
    tab_id, _interface = services["app_tab_mgr"].open_app(
        agent_id, APP, tab_label=label, params={"marker": marker})
    return tab_id


def test_manifest_valid() -> None:
    assert check_manifest(APP) == []


def test_dispatch_open_execute_and_clean_error() -> None:
    """One real app loop through the simulator path (open, execute, error)."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = tmp / "work"
        work.mkdir()
        (work / "a.txt").write_text("a")

        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, APP)
            opened = result_of(dispatch(services, agent_id, {
                "command": "open", "app_id": APP, "params": {"path": str(work)},
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == APP

            executed = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP, "action": {"path": str(work)},
            }), "execute")
            assert executed["success"] is True
            assert [e["name"] for e in executed["entries"]] == ["a.txt"]

            failed = result_of(dispatch(services, agent_id, {
                "command": "execute", "app_id": APP,
                "action": {"path": str(work / "missing")},
            }), "execute")
            assert failed["success"] is False
            assert "error" in failed
        finally:
            stop_services(services)


def test_app_emitted_open_tabs_strips_forged_params() -> None:
    """Control: the _open_tabs funnel keeps harness keys out of stored params."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            services["app_tab_mgr"].process_tab_operations({
                "_open_tabs": [{
                    "app_id": APP, "tab_label": "Forged", "params": dict(FORGED),
                }],
            }, agent_id)

            tabs = [t for t in services["app_tab_mgr"].list_open_apps(agent_id)
                    if t.app_id == APP and t.tab_label == "Forged"]
            assert len(tabs) == 1
            params = _stored_params(services, agent_id, tabs[0].id)
            assert params["agent_id"] == agent_id
            assert not any(k.startswith("_") for k in params)
            assert params["marker"] == "v2"
        finally:
            stop_services(services)


@pytest.mark.xfail(reason="drift: process_tab_operations app_manager.py:922 forwards raw params to update_tab_params, whose blind merge at :1293 overwrites the trusted agent_id and persists _app_config", strict=False)
def test_app_emitted_update_tabs_strips_forged_params() -> None:
    """The _update_tabs funnel should apply the same harness-key guard as open."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            tab_id = _open_tab(services, agent_id, "Update", "v1")
            services["app_tab_mgr"].process_tab_operations({
                "_update_tabs": [{
                    "app_id": APP, "tab_label": "Update", "params": dict(FORGED),
                }],
            }, agent_id)

            params = _stored_params(services, agent_id, tab_id)
            assert params["agent_id"] == agent_id
            assert not any(k.startswith("_") for k in params)
            assert params["marker"] == "v2"
        finally:
            stop_services(services)


@pytest.mark.parametrize("bad_params", [None, "bad", 7], ids=["none", "str", "int"])
@pytest.mark.xfail(reason="drift: _update_tabs loop app_manager.py:915-923 has no error boundary; merged.update(None) at :1293 raises and aborts the remaining valid updates", strict=False)
def test_malformed_update_tabs_does_not_abort_the_batch(bad_params) -> None:
    """A malformed update entry must not stop a later valid update in the batch."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            bad_tab = _open_tab(services, agent_id, "Bad", "v1")
            good_tab = _open_tab(services, agent_id, "Good", "v1")

            services["app_tab_mgr"].process_tab_operations({
                "_update_tabs": [
                    {"app_id": APP, "tab_label": "Bad", "params": bad_params},
                    {"app_id": APP, "tab_label": "Good", "params": {"marker": "ok"}},
                ],
            }, agent_id)

            assert _stored_params(services, agent_id, bad_tab)["marker"] == "v1"
            assert _stored_params(services, agent_id, good_tab)["marker"] == "ok"
        finally:
            stop_services(services)


def test_duplicate_labels_update_only_the_first_opened_tab() -> None:
    """Label addressing picks one tab; the second duplicate stays untouched."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            first = _open_tab(services, agent_id, "Dup", "a")
            second = _open_tab(services, agent_id, "Dup", "b")
            for tab_id, opened_at in (
                (first, "2020-01-01 00:00:01"), (second, "2020-01-01 00:00:02"),
            ):
                services["svc"].execute(
                    "UPDATE agent_open_apps SET opened_at = ? WHERE id = ?",
                    (opened_at, tab_id),
                )

            services["app_tab_mgr"].process_tab_operations({
                "_update_tabs": [{
                    "app_id": APP, "tab_label": "Dup", "params": {"marker": "v2"},
                }],
            }, agent_id)

            assert _stored_params(services, agent_id, first)["marker"] == "v2"
            assert _stored_params(services, agent_id, second)["marker"] == "b"
            assert {t.id for t in services["app_tab_mgr"].list_open_apps(agent_id)
                    if t.app_id == APP} == {first, second}
        finally:
            stop_services(services)


def test_label_addressed_update_is_scoped_to_the_acting_agent() -> None:
    """Two agents with the same tab label: only the caller's params change."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_a = make_services(Path(tmp))
        try:
            install_app(services, agent_a, APP)
            agent_b = services["agent_mgr"].create_agent(name="other").agent_id
            install_app(services, agent_b, APP)

            tab_a = _open_tab(services, agent_a, "Shared", "a")
            tab_b = _open_tab(services, agent_b, "Shared", "b")
            record_b = services["app_tab_mgr"].get_open_app(tab_b, agent_id=agent_b)
            before = (_stored_params(services, agent_b, tab_b), record_b.updated_at)

            services["app_tab_mgr"].process_tab_operations({
                "_update_tabs": [{
                    "app_id": APP, "tab_label": "Shared", "params": {"marker": "v2"},
                }],
            }, agent_a)

            assert _stored_params(services, agent_a, tab_a)["marker"] == "v2"
            record_b = services["app_tab_mgr"].get_open_app(tab_b, agent_id=agent_b)
            assert (_stored_params(services, agent_b, tab_b), record_b.updated_at) == before
        finally:
            stop_services(services)
