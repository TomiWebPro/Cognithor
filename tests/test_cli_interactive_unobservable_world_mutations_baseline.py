"""Interactive CLI (`-i`) is a third control plane that mutates the agent world (#497).

``python -m cli_service.server -i`` drives menu code in
``cli_service/interactive.py`` that writes the same authoritative agent/app/time
tables both dispatch paths re-read every turn: ``cmd_agents_menu()`` flips
``context_window``, ``max_past_actions``, ``show_context_window``,
``agent_can_change_max_past_actions``, ``show_notes``, ``show_diary``,
``show_time`` and ``backup_model_ref`` through the private
``CONFIG["agent_mgr"]``; ``cmd_apps_menu()`` installs / uninstalls / disables /
enables / reconfigures apps through ``CONFIG["agent_app_mgr"]``;
``cmd_time_menu()`` rewrites the clock through the private
``CONFIG["time_svc"]``. Both ``-s`` and ``-i`` open the same
``data/cognithor.db`` (``cli_service/server.py:33`` vs
``cli_service/interactive.py:57-58``). A shared helper ``_cli_record`` now
writes one compact cause row per menu mutation (the REST writer's shape), but
neither dispatch path accepts a replayable brace command for these
transitions, so a human rehearsing in ``-s`` still cannot reproduce a menu
mutation as an in-world command.

This is distinct from open #486 (REST-only app mutations via
``api_service/routers/apps_router.py``), open #489 (scoped to
``PUT /agents/{id}`` and explicitly excluding ``show_notes``/``show_diary``),
and open #334 (the REST ``PUT /time/config`` route): none of them names the
interactive menus or the ``CONFIG`` dict.

Observation smokes only (agent.md rule 1): structural facts (shared DB path,
private managers, menu mutation calls, cause rows only through the shared
helper, dispatch vocabulary without a mirror command) plus one functional flip
through the same manager calls the menus make — a ``show_notes`` toggle and an
app install/enable that reshape the rebuilt context. The cause-row pins have
flipped (the helper landed); the replayable-command pin is still a KNOWN
BASELINE. No issue Status is flipped.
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


def _cli_py_files() -> list[Path]:
    return sorted((Path(ROOT) / "cli_service").rglob("*.py"))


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


def test_agents_menu_mutates_world_flags_directly_known_baseline() -> None:
    """KNOWN BASELINE (#497): the agents menu writes flags directly + a cause row."""
    src = inspect.getsource(interactive.cmd_agents_menu)
    for token in (
        "update_agent(agent.agent_id, show_notes=",
        "update_agent(agent.agent_id, show_diary=",
        "update_agent(agent.agent_id, show_context_window=",
        "update_agent(agent.agent_id, context_window=",
        "update_agent(agent.agent_id, max_past_actions=",
        "update_agent(agent.agent_id, backup_model_ref=",
    ):
        assert token in src
    # The mutation still bypasses the dispatch path, but it is no longer silent:
    # the flag writes go through the shared cause-row helper.
    assert "_cli_record(" in src
    assert "past.record_action(" not in src
    assert "record_past_action" not in src


def test_apps_menu_mutates_capability_set_directly_known_baseline() -> None:
    """KNOWN BASELINE (#497): the apps menu installs/configs with no cause row."""
    src = inspect.getsource(interactive.cmd_apps_menu)
    for token in (
        "agent_app_mgr.install_app(",
        "agent_app_mgr.uninstall_app(",
        "agent_app_mgr.disable_app(",
        "agent_app_mgr.enable_app(",
        "agent_app_mgr.set_app_config(",
    ):
        assert token in src
    assert "record_action" not in src
    assert "past_actions_svc" not in src
    assert "record_past_action" not in src


def test_time_menu_rewrites_the_clock_directly_known_baseline() -> None:
    """KNOWN BASELINE (#497): the time menu writes the clock with no cause row."""
    src = inspect.getsource(interactive.cmd_time_menu)
    assert "time_svc.set_config(" in src
    assert "record_action" not in src
    assert "past_actions_svc" not in src
    assert "record_past_action" not in src


def test_cli_cause_rows_go_through_the_shared_helper_known_baseline() -> None:
    """KNOWN BASELINE (#497): `_cli_record` is the one cause writer under `cli_service/`."""
    hits = [
        str(p)
        for p in _cli_py_files()
        if "record_action" in p.read_text(encoding="utf-8")
    ]
    assert hits == [str(Path(ROOT) / "cli_service" / "interactive.py")]
    src = inspect.getsource(interactive._cli_record)
    assert "past.record_action(" in src
    # Bounded, content-free and never raising - same shape as the REST writer.
    assert "summary or \"\" [:300]" in src or '(summary or "")[:300]' in src
    assert "except Exception:" in src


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
    """KNOWN BASELINE (#497): the menus' own manager calls leave no trace."""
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
