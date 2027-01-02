"""App sets: one step gives an agent a working group of apps and changes none it has."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from api_service.routers import apps_router
from app_check import ROOT, make_services, stop_services
from apps_service import APP_SETS, basics_first, get_app_set
from apps_service.sets import BASIC_APPS
from core.app.list_apps import _CATALOG_MAX_APPS, ListAppsHandler


@pytest.fixture(scope="module")
def services(tmp_path_factory):
    services, _ = make_services(tmp_path_factory.mktemp("sets"))
    yield services
    stop_services(services)


@pytest.fixture
def world(services):
    agent = services["agent_mgr"].create_agent(name="new")
    return SimpleNamespace(agent=agent.agent_id, apps=services["agent_app_mgr"], **services)


def _install(world, set_id):
    return apps_router.install_set(
        agent_id=world.agent, set_id=set_id, agent_app_mgr=world.apps,
        app_registry=world.app_registry, past_actions_svc=world.past_actions_svc,
        time_svc=world.time_svc, _="t")


def test_sets_name_real_apps_once():
    real = {p.parent.name for p in (ROOT / "apps").glob("*/manifest.py")}
    assert set(BASIC_APPS) <= real
    assert [s.id for s in APP_SETS] == ["everyday", "coding", "research"]
    for s in APP_SETS:
        assert set(s.app_ids) <= real and len(set(s.app_ids)) == len(s.app_ids)
    assert "terminal" not in get_app_set("everyday").app_ids


def test_every_set_installs_in_full(world):
    for s in APP_SETS:
        result = _install(world, s.id)
        assert result["unavailable"] == []
        assert set(result["installed"]) | set(result["already_installed"]) == set(s.app_ids)
    again = _install(world, "coding")
    assert again["installed"] == [] and len(again["already_installed"]) == 15


def test_a_set_leaves_apps_alone_that_are_there(world):
    world.apps.install_app(world.agent, "terminal", config='{"mode": "mine"}')
    world.apps.disable_app(world.agent, "terminal")
    world.apps.install_app(world.agent, "reminder")
    before = vars(world.apps.get_agent_app(world.agent, "terminal"))

    result = _install(world, "coding")

    assert result["already_installed"] == ["terminal"]
    assert vars(world.apps.get_agent_app(world.agent, "terminal")) == before
    assert world.apps.get_agent_app(world.agent, "reminder") is not None


def test_an_app_that_is_switched_off_is_reported_and_left_out(world):
    world.app_registry.update_app("git", is_available=False)
    try:
        assert _install(world, "coding")["unavailable"] == ["git"]
    finally:
        world.app_registry.update_app("git", is_available=True)
    assert world.apps.get_agent_app(world.agent, "git") is None


def test_one_note_per_set_and_none_when_nothing_changed(world):
    def notes():
        rows = world.past_actions_svc.get_recent_actions(world.agent, 50)
        return [r.summary for r in rows if r.app_id == "__list_apps__"]

    _install(world, "everyday")
    _install(world, "everyday")
    assert len(notes()) == 1 and "everyday" in notes()[0] and "web_search" in notes()[0]


def test_unknown_set_is_404(world):
    with pytest.raises(HTTPException) as error:
        _install(world, "nothing")
    assert error.value.status_code == 404


def test_an_agent_with_every_app_still_sees_the_basics_first(world):
    for app in world.app_registry.list_apps():
        world.apps.install_app(world.agent, app.app_id)
    handler = ListAppsHandler(world.app_registry, world.apps)
    lines = [x for x in handler.generate_interface({"agent_id": world.agent}).splitlines()
             if x.startswith('  {"command": "open"')]
    assert len(lines) <= _CATALOG_MAX_APPS
    for app_id, line in zip(BASIC_APPS, lines):
        assert f'"app_id": "{app_id}"' in line
    shown = handler.execute({"agent_id": world.agent})["apps"]
    assert tuple(shown[:len(BASIC_APPS)]) == BASIC_APPS


def test_other_apps_keep_their_order():
    assert basics_first(["b", "terminal", "a", "edit_file"]) == ["edit_file", "terminal", "b", "a"]
