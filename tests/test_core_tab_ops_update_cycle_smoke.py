"""Tab ops: ``_update_tabs`` is a distinct param-write path from ``open_app``.

Siblings pin cycle-safe, non-JSON coercion on the ``open_app`` funnel, but an
app-emitted ``_update_tabs`` spec reaches ``update_tab_params`` instead: it
merges into already-stored params and only then runs ``_json_persist_safe``.
A human reopening such a tab must see usable JSON, not a crashed turn or a
half-written row. This file observes the stored params and write timestamp on
that exact path, plus one real app loop through the simulator dispatch.

Observations are state we set — stored JSON values, row timestamps and result
status — never rendered wording.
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
from core.app.app_manager import _CIRCULAR_REF_MARKER
from log_service import DbLogHandler

APP = "list_directory"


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


def _open_tab(services: dict, agent_id: str, label: str) -> str:
    install_app(services, agent_id, APP)
    tab_id, _interface = services["app_tab_mgr"].open_app(
        agent_id, APP, tab_label=label, params={"k": "v1"})
    return tab_id


def _stored(services: dict, agent_id: str, tab_id: str) -> dict:
    record = services["app_tab_mgr"].get_open_app(tab_id, agent_id=agent_id)
    assert record is not None
    return json.loads(record.params)


def _updated_at(services: dict, tab_id: str) -> str:
    row = services["svc"].query_one(
        "SELECT updated_at FROM agent_open_apps WHERE id = ?", (tab_id,))
    return row["updated_at"]


def _update(services: dict, agent_id: str, label: str, params: dict) -> None:
    services["app_tab_mgr"].process_tab_operations({
        "_update_tabs": [{"app_id": APP, "tab_label": label, "params": params}],
    }, agent_id)


def test_manifest_valid() -> None:
    assert check_manifest(APP) == []


def test_open_execute_and_clean_error_through_dispatch() -> None:
    """One real app loop: open, execute, then a clean failing execute."""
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


def test_update_tabs_cycle_is_persisted_with_marker() -> None:
    """A self-referential app update reaches storage as valid JSON."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            tab_id = _open_tab(services, agent_id, "Cycle")
            params: dict = {"k": "v2"}
            params["self"] = params

            _update(services, agent_id, "Cycle", params)

            stored = _stored(services, agent_id, tab_id)
            assert stored["k"] == "v2"
            assert stored["self"]["self"] == _CIRCULAR_REF_MARKER
            assert stored["agent_id"] == agent_id
        finally:
            stop_services(services)


def test_update_tabs_coerces_set_and_tuple_values() -> None:
    """Non-JSON containers in an update are written as JSON arrays."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            tab_id = _open_tab(services, agent_id, "Containers")

            _update(services, agent_id, "Containers",
                    {"s": {1, 2}, "t": (1, "x")})

            stored = _stored(services, agent_id, tab_id)
            assert sorted(stored["s"]) == [1, 2]
            assert stored["t"] == [1, "x"]
            assert stored["k"] == "v1"  # the original merge key survives
        finally:
            stop_services(services)


def test_update_tabs_noop_does_not_churn_updated_at() -> None:
    """Re-sending identical params keeps the stored write timestamp."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            tab_id = _open_tab(services, agent_id, "Noop")
            _update(services, agent_id, "Noop", {"k": "v2"})
            written_at = _updated_at(services, tab_id)

            _update(services, agent_id, "Noop", {"k": "v2"})

            assert _updated_at(services, tab_id) == written_at
            assert _stored(services, agent_id, tab_id)["k"] == "v2"
        finally:
            stop_services(services)
