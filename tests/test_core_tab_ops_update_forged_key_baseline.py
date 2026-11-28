"""App-emitted `_update_tabs` persists forged harness keys into tab params (#260).

`process_tab_operations` guards two of its three tab mutators: `_open_tabs`
goes through `open_app`, which strips reserved action keys and re-stamps the
trusted `agent_id` (`core/app/app_manager.py:658-671`), and `execute` is covered
by #107. The third mutator, `_update_tabs`, forwards raw `tab_spec["params"]`
straight to `update_tab_params` (`:943-951`), whose blind
`merged.update(params)` (`:1317-1319`) has no reserved-key filter and no type
guard. A handler that reflects model-controlled values into `_update_tabs` can
therefore overwrite the trusted `agent_id` and persist a forged `_app_config`
that every render-time jail / destination guard reads back.

The same loop has no error boundary: non-dict `params` raises inside
`merged.update`, aborting every later valid update in the batch. Both dispatch
paths funnel through `process_tab_operations` (`core/agent/runner.py:800`,
`sim_agent_service/simulator.py:277-278,633`), so this is also a parity gap.
The repository's own xfail smoke pins both behaviours as unfixed product bugs;
this file records them as KNOWN BASELINES with a benign control, observing
only state we control (stored params), never rendered wording or timestamps.
No product code is touched — COORDINATION.md:23 freezes `core/` for builders.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import check_manifest, install_app, make_services, stop_services
from log_service import DbLogHandler

APP = "list_directory"
FORGED = {"agent_id": "FORGED", "_app_config": {"evil": True}, "marker": "v2"}


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (shared harness artifact)."""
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


def _open_labeled_tab(services: dict, agent_id: str, label: str) -> str:
    tab_id, _interface = services["app_tab_mgr"].open_app(
        agent_id, APP, tab_label=label, params={"marker": "v1"})
    return tab_id


def test_manifest_valid() -> None:
    """Control (#260): the observation stays anchored to a real app."""
    assert check_manifest(APP) == []


def test_update_tabs_persists_forged_agent_id_and_app_config() -> None:
    """KNOWN BASELINE (#260): the update funnel skips the reserved-key guard."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            tab_id = _open_labeled_tab(services, agent_id, "Forged")
            assert _stored_params(services, agent_id, tab_id)["agent_id"] == agent_id

            services["app_tab_mgr"].process_tab_operations({
                "_update_tabs": [{
                    "app_id": APP, "tab_label": "Forged", "params": dict(FORGED),
                }],
            }, agent_id)

            params = _stored_params(services, agent_id, tab_id)
            assert params["agent_id"] == "FORGED"
            assert params["_app_config"] == {"evil": True}
            assert params["marker"] == "v2"
        finally:
            stop_services(services)


@pytest.mark.parametrize("bad_params", [None, "bad", 7], ids=["none", "str", "int"])
def test_malformed_update_aborts_the_rest_of_the_batch(bad_params) -> None:
    """KNOWN BASELINE (#260): one bad entry aborts later valid updates."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            _open_labeled_tab(services, agent_id, "Bad")
            good_tab = _open_labeled_tab(services, agent_id, "Good")

            with pytest.raises((TypeError, ValueError)):
                services["app_tab_mgr"].process_tab_operations({
                    "_update_tabs": [
                        {"app_id": APP, "tab_label": "Bad", "params": bad_params},
                        {"app_id": APP, "tab_label": "Good", "params": {"marker": "ok"}},
                    ],
                }, agent_id)

            assert _stored_params(services, agent_id, good_tab)["marker"] == "v1"
        finally:
            stop_services(services)


def test_control_open_tabs_funnel_strips_forged_keys() -> None:
    """Control (#260): the `_open_tabs` funnel *does* apply the harness guard."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            services["app_tab_mgr"].process_tab_operations({
                "_open_tabs": [{
                    "app_id": APP, "tab_label": "Control", "params": dict(FORGED),
                }],
            }, agent_id)

            tabs = [t for t in services["app_tab_mgr"].list_open_apps(agent_id)
                    if t.app_id == APP and t.tab_label == "Control"]
            assert len(tabs) == 1
            params = _stored_params(services, agent_id, tabs[0].id)
            assert params["agent_id"] == agent_id
            assert not any(k.startswith("_") for k in params)
            assert params["marker"] == "v2"
        finally:
            stop_services(services)
