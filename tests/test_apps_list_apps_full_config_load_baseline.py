"""__list_apps__ reads app ids only, not each app's config blob (#462).

``list_enabled_agent_apps()`` issues ``SELECT *`` and materialises the full
config JSON per row. The ``__list_apps__`` handlers only ever need ``app_id``,
and this persistent tab rebuilds every turn, so they call
``list_enabled_agent_app_ids()`` instead. ``generate_interface()`` still
resolves every install from the registry (the "+N more" marker counts
registry-known apps); that is pinned below. The file keeps its original name.

Observation smokes, no wording snapshots: pin the two queries structurally,
then drive the real handler with a recording registry and a fake manager.
"""

from __future__ import annotations

import inspect
from types import SimpleNamespace

from app_check import ROOT  # puts ROOT on sys.path

from apps_service.database import AgentAppManager
from core.app.list_apps import _CATALOG_MAX_APPS, ListAppsHandler

N_INSTALLED = _CATALOG_MAX_APPS + 6


class _RecordingRegistry:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def get_app(self, app_id: str):
        self.calls.append(app_id)
        return SimpleNamespace(app_id=app_id, name=app_id, description="")


class _FakeManager:
    """Serves ids only; loading full records is a failure."""

    def __init__(self, n: int) -> None:
        self._ids = [f"app_{i:03d}" for i in range(n)]

    def list_enabled_agent_app_ids(self, agent_id: str):
        return self._ids

    def list_enabled_agent_apps(self, agent_id: str):
        raise AssertionError("__list_apps__ must not load full app records")


def test_full_record_query_still_selects_star() -> None:
    """#462: the record query still loads config, so the tab must avoid it."""
    src = inspect.getsource(AgentAppManager.list_enabled_agent_apps)
    assert "SELECT * FROM agent_apps" in src
    assert "self._row_to_record(r)" in src

    row_src = inspect.getsource(AgentAppManager._row_to_record)
    assert 'config=row["config"]' in row_src
    assert 'installed_at=row["installed_at"]' in row_src


def test_handlers_query_app_ids_only() -> None:
    """#462: both consumers use the ids query, which selects one column."""
    for fn in (ListAppsHandler.generate_interface, ListAppsHandler.execute):
        src = inspect.getsource(fn)
        assert "list_enabled_agent_app_ids(agent_id)" in src
        assert "ia.config" not in src
    ids_src = inspect.getsource(AgentAppManager.list_enabled_agent_app_ids)
    assert "SELECT app_id FROM agent_apps" in ids_src
    assert "SELECT *" not in ids_src


def test_generate_interface_resolves_every_install_before_cap() -> None:
    """#462: N registry lookups for a panel capped at _CATALOG_MAX_APPS lines."""
    registry = _RecordingRegistry()
    handler = ListAppsHandler(registry, _FakeManager(N_INSTALLED))

    text = handler.generate_interface({"agent_id": "a1"})

    # Every install is resolved from the registry, not just the shown 24.
    assert registry.calls == [f"app_{i:03d}" for i in range(N_INSTALLED)]
    assert len(registry.calls) > _CATALOG_MAX_APPS
    assert sum(
        line.startswith('  {"command": "open"') for line in text.splitlines()
    ) == _CATALOG_MAX_APPS


def test_execute_returns_only_app_ids() -> None:
    """Observation (#462): the full catalog is returned as bare app_ids."""
    handler = ListAppsHandler(_RecordingRegistry(), _FakeManager(N_INSTALLED))
    result = handler.execute({"agent_id": "a1"})

    assert result["app_count"] == N_INSTALLED
    assert result["apps"] == [f"app_{i:03d}" for i in range(N_INSTALLED)]
