"""__list_apps__ loads every enabled app's full config blob but reads only app_id (#462).

``AgentAppManager.list_enabled_agent_apps()`` (apps_service/database.py:434-440)
issues ``SELECT * FROM agent_apps`` and runs every row through
``_row_to_record()``, which materialises ``config=row["config"]`` (the full JSON
string) along with id / is_enabled / timestamps — all discarded by the only two
consumers: ``ListAppsHandler.generate_interface()`` and ``.execute()`` both read
just ``ia.app_id``.  Worse, ``generate_interface()`` resolves every install via
``_app_registry.get_app()`` *before* the ``_CATALOG_MAX_APPS = 24`` display guard,
so ~N-24 registry lookups per render are pure waste.  ``__list_apps__`` is an
always-open persistent system tab and the runner builds context twice per turn,
so the full-table read is paid twice every turn yet never reaches the interface.

Observation smokes, no wording snapshots: pin the SELECT * / config-materialising
boundary structurally, then drive the real handler with a recording registry and
a fake manager and watch every install get resolved while only 24 lines render —
and the discarded config never appearing in execute()'s output.  No core edits.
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
    """Returns records carrying a large config blob the handlers never read."""

    def __init__(self, n: int) -> None:
        self._records = [
            SimpleNamespace(
                id=i,
                agent_id="a1",
                app_id=f"app_{i:03d}",
                is_enabled=True,
                config="x" * 4096,  # the full JSON blob, eagerly "loaded"
                installed_at=None,
                updated_at=None,
            )
            for i in range(n)
        ]

    def list_enabled_agent_apps(self, agent_id: str):
        return self._records


def test_list_enabled_apps_selects_star_and_materializes_config_known_baseline() -> None:
    """KNOWN BASELINE (#462): full rows (incl. config) are loaded then discarded."""
    src = inspect.getsource(AgentAppManager.list_enabled_agent_apps)
    assert "SELECT * FROM agent_apps" in src
    assert "self._row_to_record(r)" in src

    row_src = inspect.getsource(AgentAppManager._row_to_record)
    assert 'config=row["config"]' in row_src
    assert 'installed_at=row["installed_at"]' in row_src


def test_handlers_read_only_app_id_known_baseline() -> None:
    """KNOWN BASELINE (#462): neither consumer ever reads the loaded config."""
    for fn in (ListAppsHandler.generate_interface, ListAppsHandler.execute):
        src = inspect.getsource(fn)
        assert "list_enabled_agent_apps(agent_id)" in src
        assert "ia.app_id" in src
        assert "ia.config" not in src


def test_generate_interface_resolves_every_install_before_cap_known_baseline() -> None:
    """KNOWN BASELINE (#462): N registry lookups for a 24-line panel."""
    registry = _RecordingRegistry()
    handler = ListAppsHandler(registry, _FakeManager(N_INSTALLED))

    text = handler.generate_interface({"agent_id": "a1"})

    # Every install is resolved from the registry, not just the shown 24.
    assert registry.calls == [f"app_{i:03d}" for i in range(N_INSTALLED)]
    assert len(registry.calls) > _CATALOG_MAX_APPS
    assert sum(
        line.startswith('  {open_app:"') for line in text.splitlines()
    ) == _CATALOG_MAX_APPS


def test_execute_returns_only_app_ids_not_config_known_baseline() -> None:
    """Observation (#462): the full catalog is returned as bare app_ids."""
    handler = ListAppsHandler(_RecordingRegistry(), _FakeManager(N_INSTALLED))
    result = handler.execute({"agent_id": "a1"})

    assert result["app_count"] == N_INSTALLED
    assert result["apps"] == [f"app_{i:03d}" for i in range(N_INSTALLED)]
    assert all("x" not in a for a in result["apps"])  # no config blob in the output
