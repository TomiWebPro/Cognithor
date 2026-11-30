"""Regression pins for #260: app-emitted `_update_tabs` respects harness keys.

`process_tab_operations` now validates every `_update_tabs` entry and
`update_tab_params` filters the harness-owned keys (`agent_id`, `_app_config`,
`_tab_label`) from every caller. The trusted acting `agent_id` is re-stamped,
so a handler that reflects model-controlled values can no longer persist a
forged scoping/authority marker. App-owned underscore state (terminal's
`_last_stdout` family) is deliberately preserved — dropping every `_` key here
would break the app-composition contract that `open_app` cannot express.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
from log_service import DbLogHandler

APP = "list_directory"
FORGED = {"agent_id": "FORGED", "_app_config": {"evil": True}, "marker": "v2"}


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


def _stored(services: dict, agent_id: str, tab_id: str) -> dict:
    record = services["app_tab_mgr"].get_open_app(tab_id, agent_id=agent_id)
    assert record is not None
    return json.loads(record.params)


def _open(services: dict, agent_id: str, label: str, marker: str = "v1") -> str:
    tab_id, _ = services["app_tab_mgr"].open_app(
        agent_id, APP, tab_label=label, params={"marker": marker}
    )
    return tab_id


def test_update_tabs_funnel_drops_forged_harness_keys() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            tab_id = _open(services, agent_id, "Forged")

            services["app_tab_mgr"].process_tab_operations({
                "_update_tabs": [{
                    "app_id": APP, "tab_label": "Forged", "params": dict(FORGED),
                }],
            }, agent_id)

            params = _stored(services, agent_id, tab_id)
            assert params["agent_id"] == agent_id
            assert "_app_config" not in params
            assert "_tab_label" not in params
            assert params["marker"] == "v2"
        finally:
            stop_services(services)


def test_direct_update_tab_params_filters_harness_keys() -> None:
    """Defence in depth: the mutator itself, not only the funnel, is safe."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            tab_id = _open(services, agent_id, "Direct")
            services["app_tab_mgr"].update_tab_params(
                tab_id,
                {"agent_id": "FORGED", "_app_config": {"evil": True}, "marker": "v3"},
                agent_id=agent_id,
            )
            params = _stored(services, agent_id, tab_id)
            assert params["agent_id"] == agent_id
            assert "_app_config" not in params
            assert params["marker"] == "v3"
        finally:
            stop_services(services)


@pytest.mark.parametrize("bad", [None, "bad", 7, ["x"]], ids=["none", "str", "int", "list"])
def test_malformed_update_entry_is_skipped_and_batch_continues(bad) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            bad_tab = _open(services, agent_id, "Bad", "v1")
            good_tab = _open(services, agent_id, "Good", "v1")

            services["app_tab_mgr"].process_tab_operations({
                "_update_tabs": [
                    {"app_id": APP, "tab_label": "Bad", "params": bad},
                    {"app_id": APP, "tab_label": "Good", "params": {"marker": "ok"}},
                ],
            }, agent_id)

            assert _stored(services, agent_id, bad_tab)["marker"] == "v1"
            assert _stored(services, agent_id, good_tab)["marker"] == "ok"
        finally:
            stop_services(services)


def test_non_dict_update_entry_is_skipped_without_aborting_batch() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            good_tab = _open(services, agent_id, "Good", "v1")

            services["app_tab_mgr"].process_tab_operations({
                "_update_tabs": [
                    "not-a-dict",
                    {"app_id": APP, "tab_label": "Good", "params": {"marker": "ok"}},
                ],
            }, agent_id)

            assert _stored(services, agent_id, good_tab)["marker"] == "ok"
        finally:
            stop_services(services)


def test_app_owned_underscore_state_still_persists() -> None:
    """Terminal-style `_last_*` params are app state, not harness keys."""
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            install_app(services, agent_id, APP)
            tab_id = _open(services, agent_id, "TerminalLike")

            services["app_tab_mgr"].process_tab_operations({
                "_update_tabs": [{
                    "app_id": APP, "tab_label": "TerminalLike",
                    "params": {
                        "_last_stdout": "42\n",
                        "_last_exit_code": 0,
                        "agent_id": "FORGED",
                    },
                }],
            }, agent_id)

            params = _stored(services, agent_id, tab_id)
            assert params["_last_stdout"] == "42\n"
            assert params["_last_exit_code"] == 0
            assert params["agent_id"] == agent_id
        finally:
            stop_services(services)
