"""Post-fix regression pins for #260: app-emitted `_update_tabs` respects harness keys.

`process_tab_operations` validates every `_update_tabs` entry and
`update_tab_params` filters the harness-owned keys (`agent_id`, `_app_config`,
`_tab_label`) from every caller, then the funnel re-stamps the trusted acting
`agent_id`. A handler that reflects model-controlled values can therefore no
longer persist a forged scoping/authority marker. Malformed entries are skipped
one by one, so a bad spec no longer aborts the rest of the batch.

Observation is limited to state we control (stored params), never rendered
wording or timestamps. The `_open_tabs` control shows the sibling funnel applies
the same guard.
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


def test_update_tabs_drops_forged_harness_keys_fixed() -> None:
    """The update funnel keeps the trusted agent_id and drops `_app_config`."""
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
            assert params["agent_id"] == agent_id
            assert "_app_config" not in params
            assert "_tab_label" not in params
            assert params["marker"] == "v2"
        finally:
            stop_services(services)


@pytest.mark.parametrize(
    "bad_params", [None, "bad", 7, ["x"]], ids=["none", "str", "int", "list"]
)
def test_malformed_update_is_skipped_and_batch_continues_fixed(bad_params) -> None:
    """One bad entry is skipped; the following valid update still applies."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            bad_tab = _open_labeled_tab(services, agent_id, "Bad")
            good_tab = _open_labeled_tab(services, agent_id, "Good")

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


def test_control_open_tabs_funnel_strips_forged_keys() -> None:
    """Control (#260): the `_open_tabs` funnel applies the same harness guard."""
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
