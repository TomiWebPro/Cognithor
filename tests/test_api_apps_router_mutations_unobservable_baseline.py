"""Per-agent app install/enable/disable/config are REST-only world mutations (#486).

``install_app``, ``uninstall_app``, ``enable_app``, ``disable_app`` and
``set_app_config`` in ``api_service/routers/apps_router.py`` reshape an agent's
whole capability set: apps appear/disappear from ``__list_apps__``, ``execute``
starts being allowed or refused, and stored config is injected into every later
execute as ``_app_config``. Yet none of those routes calls ``record_action``,
neither dispatch path accepts a replayable brace command for them, and no tab
renders the transition — only its effect. A human rehearsing in
``python -m cli_service.server -s`` sees a world that changed with no cause line
in ``__past_actions__`` and no command that could reproduce it.

These are KNOWN BASELINE observation smokes (agent.md rule 1: observe, don't
assert wording): pin the absent cause writer, replayable command and mutation
tab, plus one functional observation of a config/install/enable flip that
changes the world while leaving the past-action ledger untouched. The frozen
``api_service`` exception is used exactly as in #310/#319/#320/#332 — no code
under it (or under ``core`` / ``sim_agent_service``) is edited, and no issue
Status is flipped. A fix that emits a cause row and a replayable command flips
these pins.
"""

from __future__ import annotations

import inspect
import logging
import tempfile
from pathlib import Path

import pytest

from api_service.routers import apps_router
from app_check import ROOT, make_services, stop_services
from log_service import DbLogHandler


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


def _api_py_files() -> list[Path]:
    return sorted((Path(ROOT) / "api_service").rglob("*.py"))


def test_mutation_routes_record_no_past_action_known_baseline() -> None:
    """KNOWN BASELINE (#486): the five routes mutate the world, record nothing."""
    src = inspect.getsource(apps_router)
    for fn in ("install_app", "uninstall_app", "enable_app", "disable_app", "set_app_config"):
        assert f"def {fn}" in src
    assert "record_action" not in src
    assert "past_actions_svc" not in src
    assert "record_past_action" not in src

    hits = [str(p) for p in _api_py_files()
            if "record_action" in p.read_text(encoding="utf-8")]
    assert hits == []


def test_no_replayable_app_mutation_command_in_either_path_known_baseline() -> None:
    """KNOWN BASELINE (#486): no brace command mirrors the REST mutations."""
    for rel in ("core/agent/runner.py", "sim_agent_service/simulator.py"):
        src = (Path(ROOT) / rel).read_text(encoding="utf-8")
        for token in ("install_app", "uninstall_app", "enable_app",
                      "disable_app", "set_app_config"):
            assert token not in src


def test_no_tab_represents_app_mutations_known_baseline() -> None:
    """KNOWN BASELINE (#486): system tabs and __list_apps__ show effect only."""
    mgr_src = (Path(ROOT) / "core" / "app" / "app_manager.py").read_text(encoding="utf-8")
    assert '"__list_apps__"' in mgr_src
    assert '"__past_actions__"' in mgr_src
    assert "_SYSTEM_PERSISTENT_APPS" in mgr_src
    for token in ("__app_mutations__", "install_app", "config_set", "Cause:"):
        assert token not in mgr_src

    catalog = (Path(ROOT) / "core" / "app" / "list_apps.py").read_text(encoding="utf-8")
    assert "list_enabled_agent_apps" in catalog  # the effect: which apps are on
    assert "app_count" in catalog
    assert "open_app" in catalog
    for token in ("record_action", "config_set", "Cause:", "set_app_config"):
        assert token not in catalog


def test_rest_mutations_change_world_without_a_cause_line_known_baseline() -> None:
    """KNOWN BASELINE (#486): a flip is visible but has no cause or replay command."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            mgr = services["agent_app_mgr"]
            past = services["past_actions_svc"]
            before = past.count_actions(aid)

            # The REST routes' only effects (api_service is frozen): world state.
            assert mgr.install_app(agent_id=aid, app_id="list_directory") is not None
            assert mgr.enable_app(aid, "list_directory") is not None
            assert mgr.set_app_config(aid, "list_directory", '{"max_entries": 3}') is not None

            record = mgr.get_agent_app(aid, "list_directory")
            assert record is not None and record.is_enabled
            assert "max_entries" in (record.config or "")

            # No cause row was written by any of the three mutations.
            assert past.count_actions(aid) == before

            ctx = services["app_tab_mgr"].get_agent_context(aid)
            assert "list_directory" in ctx  # effect is rendered
            for token in ("installed", "config_set", "Cause:", "set_app_config"):
                assert token not in ctx
        finally:
            stop_services(services)
