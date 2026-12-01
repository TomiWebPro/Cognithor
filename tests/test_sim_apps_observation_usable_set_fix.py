"""Simulator `apps` shows the agent's usable set, not the registry (#490).

Issue #490: the simulator's ``{"command": "apps"}`` observation listed every
app in the global registry while the agent's own ``[Available Apps]`` tab and
the execute gate both use ``list_enabled_agent_apps(agent_id)`` — rehearsing
against a superset the agent can never execute. The observation now reads the
same per-agent source (metadata still joined from the registry like the tab).
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

from app_check import dispatch, install_app, make_services, stop_services
from log_service import DbLogHandler


def _apps_data(results):
    for r in results:
        if r.get("command") == "apps":
            return r["data"]
    raise AssertionError(f"no apps observation in {results!r}")


def test_apps_observation_matches_usable_set() -> None:
    """Only installed+enabled apps are listed; the catalog is not."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        with tempfile.TemporaryDirectory() as tmp:
            services, aid = make_services(Path(tmp))
            try:
                services["alarm_scheduler"].stop()
                install_app(services, aid, "list_directory")
                data = _apps_data(dispatch(services, aid, {"command": "apps"}))
                ids = [a["app_id"] for a in data]
                assert "list_directory" in ids
                # The global catalog (~100 rows) is not the observation.
                assert len(ids) < 20, len(ids)
                assert services["app_registry"].list_available_apps() and \
                    len(services["app_registry"].list_available_apps()) > len(ids)
            finally:
                stop_services(services)
    finally:
        root.handlers = saved


def test_uninstalled_app_not_listed_but_registry_keeps_it() -> None:
    """Disabling removes the app from the observation, not the registry."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        with tempfile.TemporaryDirectory() as tmp:
            services, aid = make_services(Path(tmp))
            try:
                services["alarm_scheduler"].stop()
                install_app(services, aid, "list_directory")
                assert services["agent_app_mgr"].disable_app(aid, "list_directory")
                data = _apps_data(dispatch(services, aid, {"command": "apps"}))
                assert [a["app_id"] for a in data] == []
                assert services["app_registry"].get_app("list_directory") is not None
            finally:
                stop_services(services)
    finally:
        root.handlers = saved
