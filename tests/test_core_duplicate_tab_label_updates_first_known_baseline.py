"""Regression tests for duplicate app-tab labels (#476)."""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, install_app, make_services, result_of, stop_services

APP = "list_directory"
LABEL = "Dup"


@pytest.fixture(autouse=True)
def _isolate_root_logging():
    """make_services attaches a DbLogHandler per call; drop handlers added by
    this test so a later test cannot log into a deleted temp DB and recurse."""
    root = logging.getLogger()
    before = list(root.handlers)
    yield
    for handler in list(root.handlers):
        if handler not in before:
            root.removeHandler(handler)


def _params(record):
    return json.loads(record.params or "{}")


def test_process_tab_operations_routes_to_older_tab_only_known_baseline() -> None:
    """FIXED (#476): a duplicate (app_id, tab_label) open is rejected.

    ``AppTabManager.open_app()`` refuses a second tab with the same label for
    a non-system app, so the ambiguity can never arise: the rejection is an
    observable ValueError at the single choke point shared by the runner,
    the simulator and ``_open_tabs``.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            install_app(services, aid, APP)
            first, _ = mgr.open_app(aid, APP, tab_label=LABEL, params={"path": tmp})
            with pytest.raises(ValueError, match="already open"):
                mgr.open_app(aid, APP, tab_label=LABEL, params={"path": tmp})

            assert mgr._find_tab_by_app_and_label(aid, APP, LABEL).id == first

            # With no ambiguity left, a labeled update reaches the one tab.
            dropped, _ = mgr.process_tab_operations(
                {"_update_tabs": [{
                    "app_id": APP,
                    "tab_label": LABEL,
                    "params": {"result": {"marker": "from-second-execute"}},
                }]},
                aid,
            )
            assert dropped == 0
            recs = {r.id: r for r in mgr.list_open_apps(aid) if r.app_id == APP}
            assert len(recs) == 1
            assert "result" in _params(recs[first])
        finally:
            stop_services(services)


def test_simulator_execute_updates_first_tab_not_the_watched_second_known_baseline() -> None:
    """FIXED (#476): the duplicate open is rejected before any execute."""
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "work"
        work.mkdir()
        (work / "a.txt").write_text("a")

        services, aid = make_services(Path(tmp))
        try:
            mgr = services["app_tab_mgr"]
            install_app(services, aid, APP)
            first, _ = mgr.open_app(aid, APP, tab_label=LABEL, params={"path": str(work)})
            with pytest.raises(ValueError, match="already open"):
                mgr.open_app(aid, APP, tab_label=LABEL, params={"path": str(work)})

            executed = result_of(dispatch(services, aid, {
                "command": "execute",
                "app_id": APP,
                "tab_label": LABEL,
                "action": {"path": str(work)},
            }), "execute")
            assert executed["success"] is True

            recs = {r.id: r for r in mgr.list_open_apps(aid) if r.app_id == APP}
            # Exactly one tab exists and it received the self-referential result.
            assert list(recs) == [first]
            assert "result" in _params(recs[first])
        finally:
            stop_services(services)
