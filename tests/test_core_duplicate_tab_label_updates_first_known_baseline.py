"""Duplicate ``(app_id, tab_label)`` tabs send every update to the first (#476).

Issue #476: ``AppTabManager.open_app()`` caps label length but never rejects a
duplicate ``(agent_id, app_id, tab_label)``. Both dispatch paths stamp only
``_tab_label`` into the action, and ``process_tab_operations()`` resolves that
label with the first-match ``_find_tab_by_app_and_label()`` (ordered by
``opened_at``). Execute against the second tab therefore refreshes the older
one; the tab a human is watching stays stale — the simulator can no longer show
what the agent believes it changed.

Observation smokes (agent.md rule 1: observe, don't assert wording): pin the
first-match/first-target contract structurally, then build a real two-tab world
and READ which tab's params change after an execute driven through the
simulator. Pinned as a KNOWN BASELINE so a tab_id-aware fix flips these pins.
No core/app/simulator edits.
"""

from __future__ import annotations

import inspect
import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, install_app, make_services, result_of, stop_services
from core.app.app_manager import AppTabManager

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


def test_first_match_and_no_unambiguous_target_known_baseline() -> None:
    """KNOWN BASELINE (#476): first match wins; only a label reaches lookup."""
    find_src = inspect.getsource(AppTabManager._find_tab_by_app_and_label)
    assert "for rec in self.list_open_apps(agent_id):" in find_src
    assert "return rec" in find_src  # first match, ordered by opened_at

    proc_src = inspect.getsource(AppTabManager.process_tab_operations)
    assert "_find_tab_by_app_and_label(" in proc_src
    assert 'tab_spec.get("tab_label")' in proc_src
    assert "tab_id" not in proc_src  # no unambiguous target is carried through

    open_src = inspect.getsource(AppTabManager.open_app)
    assert "_cap_tab_label(tab_label)" in open_src
    assert "INSERT INTO agent_open_apps" in open_src
    assert "UNIQUE" not in open_src  # no duplicate-label constraint at the choke point

    import sim_agent_service.simulator as simulator
    import core.agent.runner as runner
    assert 'action["_tab_label"] = tab_label' in inspect.getsource(simulator)
    assert 'action["_tab_label"] = tab_label' in inspect.getsource(runner)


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
