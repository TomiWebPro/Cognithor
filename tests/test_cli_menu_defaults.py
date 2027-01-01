"""Menu regression guards: Enter on navigation menus goes Back, never runs the first action."""

from __future__ import annotations

import builtins
import contextlib
import io

from cli_service import interactive
from endpoint.models import ProviderRecord


def test_enter_on_add_provider_menu_goes_back_without_mutating(monkeypatch) -> None:
    saved: list[str] = []

    class _Tracker:
        def list_providers(self):
            return []

        def save_provider(self, rec):
            saved.append(rec.name)
            return rec

    monkeypatch.setattr(builtins, "input", lambda prompt="": "")
    with contextlib.redirect_stdout(io.StringIO()):
        interactive._add_provider_menu(_Tracker())
    assert saved == []


def test_enter_on_apps_menu_goes_back(monkeypatch) -> None:
    class _Apps:
        def list_apps(self):
            return []

    class _Agents:
        def list_agents(self):
            return []

    monkeypatch.setitem(interactive.CONFIG, "app_registry", _Apps())
    monkeypatch.setitem(interactive.CONFIG, "agent_mgr", _Agents())
    monkeypatch.setitem(interactive.CONFIG, "agent_app_mgr", object())
    monkeypatch.setattr(builtins, "input", lambda prompt="": "")
    with contextlib.redirect_stdout(io.StringIO()):
        interactive.cmd_apps_menu()


def test_enter_on_models_menu_goes_back(monkeypatch) -> None:
    saved: list[str] = []

    class _Tracker:
        def save_provider(self, provider):
            saved.append(provider.name)
            return provider

    provider = ProviderRecord(name="demo", models={"m": "m"})
    monkeypatch.setattr(builtins, "input", lambda prompt="": "")
    with contextlib.redirect_stdout(io.StringIO()):
        interactive.cmd_models_menu(_Tracker(), provider)
    assert saved == ["demo"]
    assert provider.models == {"m": "m"}
