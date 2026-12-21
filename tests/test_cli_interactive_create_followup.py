"""The create-agent flow finishes the setup: model link + basic apps.

Q22 friction: the console created an agent with no model and no apps and left
the newcomer to find the two menus. The create flow now offers both steps
right after creation; these tests cover the helpers it calls.
"""
from __future__ import annotations

import inspect

from cli_service import interactive


class _FakeAppMgr:
    def __init__(self) -> None:
        self.installed: list[str] = []
        self.calls: list[tuple[str, str]] = []

    def install_app(self, agent_id: str, app_id: str):
        self.calls.append((agent_id, app_id))
        if app_id in self.installed:
            return None
        if app_id == "broken_app":
            raise RuntimeError("app not available")
        self.installed.append(app_id)
        return {"app_id": app_id}


class _FakeAgent:
    agent_id = "AGT123"
    name = "demo"


class _FakeAgentMgr:
    def __init__(self) -> None:
        self.updated: list[tuple[str, dict]] = []

    def update_agent(self, agent_id: str, **fields):
        self.updated.append((agent_id, fields))


class _FakeProvider:
    def __init__(self, name: str, api_key: str | None = None) -> None:
        self.name = name
        self.api_key = api_key


class _FakeTracker:
    def __init__(self, providers: list[_FakeProvider] | None = None) -> None:
        self.providers = providers or []
        self.saved: list[_FakeProvider] = []

    def list_providers(self):
        return list(self.providers)

    def save_provider(self, rec):
        self.saved.append(rec)
        return rec


def test_install_basic_apps_installs_the_file_apps(monkeypatch) -> None:
    recorded = []
    monkeypatch.setattr(interactive, "_cli_record", lambda *a, **k: recorded.append(a))
    mgr = _FakeAppMgr()

    got = interactive._install_basic_apps(_FakeAgent(), mgr)

    assert got == ["read_from_file", "write_to_file", "list_directory"]
    assert mgr.calls == [
        ("AGT123", "read_from_file"),
        ("AGT123", "write_to_file"),
        ("AGT123", "list_directory"),
    ]
    assert len(recorded) == 3


def test_install_basic_apps_is_idempotent_and_survives_a_missing_app(monkeypatch) -> None:
    monkeypatch.setattr(interactive, "_cli_record", lambda *a, **k: None)
    monkeypatch.setattr(interactive, "BASIC_AGENT_APPS",
                        ("read_from_file", "broken_app", "list_directory"))
    mgr = _FakeAppMgr()
    mgr.installed.append("read_from_file")

    got = interactive._install_basic_apps(_FakeAgent(), mgr)

    # already installed -> skipped; broken app -> warning, not a crash
    assert got == ["list_directory"]


def test_install_basic_apps_without_app_manager_is_a_noop() -> None:
    assert interactive._install_basic_apps(_FakeAgent(), None) == []


def test_link_primary_model_updates_the_agent(monkeypatch) -> None:
    monkeypatch.setattr(interactive, "_cli_record", lambda *a, **k: None)
    monkeypatch.setattr(interactive, "_pick_model_ref",
                        lambda tracker, title="Select model": "opencode-go::subq")
    mgr = _FakeAgentMgr()
    tracker = _FakeTracker([])

    ref = interactive._link_primary_model(_FakeAgent(), mgr, tracker=tracker)

    assert mgr.updated == [("AGT123", {"model_ref": "opencode-go::subq"})]
    assert ref == "opencode-go::subq"


def test_link_primary_model_cancelled_returns_none(monkeypatch) -> None:
    monkeypatch.setattr(interactive, "_pick_model_ref",
                        lambda tracker, title="Select model": None)
    mgr = _FakeAgentMgr()
    assert interactive._link_primary_model(_FakeAgent(), mgr, _FakeTracker()) is None
    assert mgr.updated == []


def test_ensure_provider_key_prompts_when_missing(monkeypatch) -> None:
    asked = {}
    monkeypatch.setattr(interactive, "confirm", lambda *a, **k: True)
    monkeypatch.setattr(interactive, "ask_secret",
                        lambda label, hint=None: asked.setdefault("key", "sk-test"))
    tracker = _FakeTracker([_FakeProvider("opencode-go")])

    assert interactive._ensure_provider_key("opencode-go", tracker) is True
    assert tracker.providers[0].api_key == "sk-test"
    assert tracker.saved == [tracker.providers[0]]


def test_ensure_provider_key_is_a_noop_when_set_or_declined(monkeypatch) -> None:
    called = []
    monkeypatch.setattr(interactive, "ask_secret",
                        lambda *a, **k: called.append(1) or "sk-test")
    # key already present -> no prompt
    with_key = _FakeTracker([_FakeProvider("opencode-go", api_key="sk-existing")])
    assert interactive._ensure_provider_key("opencode-go", with_key) is False
    # user declines -> no prompt
    monkeypatch.setattr(interactive, "confirm", lambda *a, **k: False)
    no_key = _FakeTracker([_FakeProvider("opencode-go")])
    assert interactive._ensure_provider_key("opencode-go", no_key) is False
    assert called == []
    # unknown provider -> no prompt
    assert interactive._ensure_provider_key("nope", no_key) is False


def test_create_flow_offers_the_model_and_apps_followup() -> None:
    src = inspect.getsource(interactive)
    assert 'confirm("Link a model now?"' in src
    assert 'confirm("Install the basic apps (read/write/list) now?"' in src
    assert "_install_basic_apps(agent" in src
