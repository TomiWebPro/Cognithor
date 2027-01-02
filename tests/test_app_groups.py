"""Apps of one kind share an entry in the list and keep their own names."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from app_check import install_app, make_services, stop_services
from apps_service import APP_GROUPS, group_apps
from apps_service.sets import BASIC_APPS
from core.app.list_apps import ListAppsHandler

APPS = {p.parent.name for p in (Path(__file__).parents[1] / "apps").glob("*/manifest.py")}


def _list(ids) -> str:
    registry = SimpleNamespace(get_app=lambda i: SimpleNamespace(
        app_id=i, name=i.title(), description=f"All about {i}."))
    agent_apps = SimpleNamespace(list_enabled_agent_app_ids=lambda agent_id: list(ids))
    return ListAppsHandler(registry, agent_apps).generate_interface({"agent_id": "a"})


def test_groups_name_existing_apps_once_and_leave_the_basic_ones_out():
    grouped = [app_id for group in APP_GROUPS for app_id in group.apps]
    assert len(grouped) == len(set(grouped))
    assert set(grouped) <= APPS
    assert not set(grouped) & set(BASIC_APPS)
    assert len({group.id for group in APP_GROUPS}) == len(APP_GROUPS)


def test_a_group_stands_where_its_first_app_was():
    entries = group_apps(["terminal", "source_rank", "git", "source_dedup", "csv_table"])
    assert [(group.id if group else None, ids) for group, ids in entries] == [
        (None, ["terminal"]), ("sources", ["source_rank", "source_dedup"]),
        (None, ["git"]), (None, ["csv_table"]),
    ]


def test_every_installed_app_is_in_the_list_by_its_own_name():
    text = _list(sorted(APPS))
    for app_id in APPS:
        assert f'"app_id": "{app_id}"' in text or f"    {app_id}: " in text, app_id
    assert "more — execute" not in text


def test_one_app_of_a_group_keeps_its_full_description():
    assert '"app_id": "source_rank"} - Source_Rank: All about source_rank.' in _list(["source_rank"])


def test_a_grouped_app_opens_under_its_own_name(tmp_path):
    services, agent_id = make_services(tmp_path)
    try:
        for app_id in ("source_rank", "source_dedup"):
            install_app(services, agent_id, app_id)
        tabs = services["app_tab_mgr"]
        tab_id, _ = tabs.open_app(agent_id, "source_rank")
        text = tabs.get_agent_context(agent_id, max_past_actions=5, context_window=100_000)
        assert "Sources - Weigh what a search found." in text
        assert tabs.get_handler("source_rank") is not None and tab_id
    finally:
        stop_services(services)
