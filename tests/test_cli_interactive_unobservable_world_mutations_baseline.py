"""Interactive CLI (`-i`) menus record a cause line for world changes (#497).

``python -m cli_service.server -i`` drives menu code in
``cli_service/interactive.py`` that writes the same authoritative agent/app/time
tables both dispatch paths re-read every turn, and shares
``data/cognithor.db`` with ``-s``. The agents, apps and time menus now record
each change through one writer, ``_cli_record``, so a human rehearsing in
``-s`` sees an in-world reason. The file keeps its original name. The menu
commands still have no replayable brace command on either dispatch path.

Observation smokes only (agent.md rule 1): structural facts (shared DB path,
private managers, menu mutation calls and their cause writer, dispatch
vocabulary without a mirror command) plus the writer producing a row and the
manager calls alone producing none.
"""

from __future__ import annotations

import inspect
import logging
import tempfile
from pathlib import Path

import pytest

import cli_service.interactive as interactive
import cli_service.server as server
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


def test_simulation_and_interactive_share_the_same_authoritative_db_known_baseline() -> None:
    """KNOWN BASELINE (#497): `-s` and `-i` open the same `data/cognithor.db`."""
    assert server.DB_PATH == Path(ROOT) / "data" / "cognithor.db"
    assert interactive.DATA_DIR / "cognithor.db" == Path(ROOT) / "data" / "cognithor.db"


def test_cli_holds_private_managers_in_a_module_global_known_baseline() -> None:
    """KNOWN BASELINE (#497): `CONFIG` carries the world writers, privately."""
    for slot in ("agent_mgr", "agent_app_mgr", "app_registry"):
        assert slot in interactive.CONFIG
    src = inspect.getsource(interactive._init_services)
    for slot in ("agent_mgr", "agent_app_mgr", "app_tab_mgr", "time_svc"):
        assert f'CONFIG["{slot}"]' in src


def test_agents_menu_records_a_cause_for_world_flags() -> None:
    """#497: the agents menu writes flags and records the cause."""
    src = inspect.getsource(interactive.cmd_agents_menu)
    for token in (
        "update_agent(agent.agent_id, show_notes=",
        "update_agent(agent.agent_id, show_diary=",
        "update_agent(agent.agent_id, show_context_window=",
        "update_agent(agent.agent_id, model_ref=",
        "update_agent(agent.agent_id, backup_model_ref=",
    ):
        assert token in src
    assert "_cli_record(" in src


def test_apps_menu_records_a_cause_for_capability_changes() -> None:
    """#497: the apps menu installs/configures and records the cause."""
    src = inspect.getsource(interactive.cmd_apps_menu)
    for token in (
        "agent_app_mgr.install_app(",
        "agent_app_mgr.uninstall_app(",
        "agent_app_mgr.disable_app(",
        "agent_app_mgr.enable_app(",
        "agent_app_mgr.set_app_config(",
    ):
        assert token in src
    assert "_cli_record(" in src


def test_time_menu_records_a_cause_for_clock_changes() -> None:
    """#497: the time menu rewrites the clock and records the cause."""
    src = inspect.getsource(interactive.cmd_time_menu)
    assert "time_svc.set_config(" in src
    assert "_cli_record(" in src


def test_cli_cause_writer_records_a_compact_row() -> None:
    """#497: ``_cli_record`` is what the menus call; it leaves one row."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        saved = dict(interactive.CONFIG)
        try:
            services["alarm_scheduler"].stop()
            past = services["past_actions_svc"]
            interactive.CONFIG["past_actions_svc"] = past
            interactive.CONFIG["time_svc"] = services["time_svc"]
            before = past.count_actions(aid)

            interactive._cli_record(aid, "__time__", "clock_set", "S" * 400)

            assert past.count_actions(aid) == before + 1
            row = past.get_recent_actions(aid, 1)[-1]
            assert row.app_id == "__time__"
            assert "clock_set" in row.content
            assert len(row.summary) <= 300
        finally:
            interactive.CONFIG.clear()
            interactive.CONFIG.update(saved)
            stop_services(services)


def test_no_replayable_cli_mutation_command_in_either_path_known_baseline() -> None:
    """KNOWN BASELINE (#497): neither dispatch path mirrors the CLI mutations."""
    import re

    from sim_agent_service import simulator as sim_mod

    runner_src = (Path(ROOT) / "core" / "agent" / "runner.py").read_text(encoding="utf-8")
    sim_src = (Path(ROOT) / "sim_agent_service" / "simulator.py").read_text(encoding="utf-8")

    # Issue #579: the runner's set lives in the shared RECOGNIZED_COMMANDS
    # frozenset; resolve either the inline literal or the shared reference.
    match = re.search(r"recognized\s*=\s*\{([^}]*)\}", runner_src)
    if match is not None:
        runner_recognized = match.group(1)
    else:
        from core.agent import command_input as _ci
        assert "recognized = RECOGNIZED_COMMANDS" in runner_src
        runner_recognized = " ".join(sorted(_ci.RECOGNIZED_COMMANDS))
    for token in (
        "install_app",
        "uninstall_app",
        "enable_app",
        "disable_app",
        "set_app_config",
        "show_notes",
        "show_diary",
        "show_context_window",
        "model_ref",
        "set_config",
    ):
        assert f'"{token}"' not in runner_recognized
        assert f"'{token}'" not in runner_recognized
    # The only `config` brace command narrows to max_past_actions on both paths.
    assert "max_past_actions" in runner_src
    assert "max_past_actions" in sim_src
    for token in ("install_app", "set_app_config", "show_notes", "show_diary"):
        assert token not in sim_mod._RECOGNIZED_EMBEDDED_COMMANDS


def test_cli_flag_and_app_flips_reshape_context_without_a_cause_line_known_baseline() -> None:
    """#497: the managers record nothing themselves; the menus must."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            agent_mgr = services["agent_mgr"]
            past = services["past_actions_svc"]
            tabs = services["app_tab_mgr"]

            before = past.count_actions(aid)
            assert agent_mgr.update_agent(aid, show_notes=False) is not None
            ctx = tabs.get_agent_context(aid, show_notes=False)
            assert "__notes__" not in ctx  # the tier the menu just deleted
            assert past.count_actions(aid) == before

            assert services["agent_app_mgr"].install_app(agent_id=aid, app_id="list_directory") is not None
            assert services["agent_app_mgr"].enable_app(aid, "list_directory") is not None
            assert past.count_actions(aid) == before
            assert "list_directory" in tabs.get_agent_context(aid, show_notes=False)
        finally:
            stop_services(services)
