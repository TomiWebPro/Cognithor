"""The operator console has ONE guided entry from a fresh install to a runnable agent.

Q22: the create flow gained model/apps/key/server steps one by one, but they were
reachable only through the menus. `Get started (guided setup)` chains them, and
is the default entry while no agent exists.
"""
from __future__ import annotations

import inspect

import pytest

from cli_service import interactive


class _FakeAgent:
    def __init__(self, agent_id: str = "AGT1", model_ref: str | None = None) -> None:
        self.agent_id = agent_id
        self.name = "demo"
        self.model_ref = model_ref


class _FakeAgentMgr:
    def __init__(self, agents: list[_FakeAgent]) -> None:
        self._agents = agents

    def list_agents(self):
        return list(self._agents)


class _FakeAppMgr:
    def __init__(self, enabled: list[str]) -> None:
        self.enabled = enabled

    def list_enabled_agent_apps(self, agent_id: str):
        return list(self.enabled)


def _patch_config(monkeypatch, agents, enabled_apps=()) -> None:
    monkeypatch.setitem(interactive.CONFIG, "agent_mgr", _FakeAgentMgr(agents))
    monkeypatch.setitem(interactive.CONFIG, "agent_app_mgr", _FakeAppMgr(list(enabled_apps)))
    monkeypatch.setitem(interactive.CONFIG, "tracker", object())
    monkeypatch.setitem(interactive.CONFIG, "config_mgr", object())


def test_no_agents_runs_the_guided_create_flow(monkeypatch) -> None:
    _patch_config(monkeypatch, [])
    called = []
    monkeypatch.setattr(interactive, "_create_agent_guided",
                        lambda: called.append(True) or True)

    assert interactive.cmd_get_started() is True
    assert called == [True]


def test_existing_agent_without_model_or_apps_gets_both_offers(monkeypatch) -> None:
    _patch_config(monkeypatch, [_FakeAgent()])
    calls = []
    monkeypatch.setattr(interactive, "_link_primary_model",
                        lambda *a: calls.append("link"))
    monkeypatch.setattr(interactive, "_install_basic_apps",
                        lambda *a: calls.append("apps"))
    monkeypatch.setattr(interactive, "_offer_server_start",
                        lambda *a: calls.append("server") or False)
    monkeypatch.setattr(interactive, "confirm", lambda *a, **k: True)
    monkeypatch.setattr(interactive, "print_hint", lambda *a, **k: None)

    assert interactive.cmd_get_started() is False
    assert calls == ["link", "apps", "server"]


def test_a_configured_agent_only_gets_the_server_offer(monkeypatch) -> None:
    _patch_config(monkeypatch, [_FakeAgent(model_ref="p::m")], enabled_apps=["read_from_file"])
    calls = []
    monkeypatch.setattr(interactive, "_link_primary_model",
                        lambda *a: calls.append("link"))
    monkeypatch.setattr(interactive, "_install_basic_apps",
                        lambda *a: calls.append("apps"))
    monkeypatch.setattr(interactive, "_offer_server_start",
                        lambda *a: calls.append("server") or True)
    monkeypatch.setattr(interactive, "print_hint", lambda *a, **k: None)

    assert interactive.cmd_get_started() is True
    assert calls == ["server"]


def test_the_menu_exposes_get_started_and_defaults_to_it_on_a_fresh_install() -> None:
    src = inspect.getsource(interactive.interactive_main)
    assert '"Get started (guided setup)"' in src
    assert "default=0 if status_agents == \"0\" else 7" in src


def test_the_agents_menu_reuses_the_guided_flow() -> None:
    src = inspect.getsource(interactive.cmd_agents_menu)
    assert "_create_agent_guided()" in src
    # the prompts live in exactly one place now
    whole = inspect.getsource(interactive)
    assert whole.count('ask("Agent name"') == 1


class _FakeProvider:
    def __init__(self, name: str, api_key: str | None = None) -> None:
        self.name = name
        self.api_key = api_key
        self.models = {"m1": {}}


class _FakeTracker:
    def __init__(self, providers) -> None:
        self._providers = providers

    def list_providers(self):
        return list(self._providers)


def test_model_picker_lists_keyed_providers_first(monkeypatch) -> None:
    seen = {}

    def fake_choose(options, title=""):
        seen.setdefault("provider_options", list(options))
        return 0

    monkeypatch.setattr(interactive, "choose", fake_choose)
    tracker = _FakeTracker([_FakeProvider("anthropic"),
                            _FakeProvider("ollama"),
                            _FakeProvider("opencode-go", api_key="k")])

    ref = interactive._pick_model_ref(tracker, "Primary model")

    assert seen["provider_options"] == ["opencode-go", "anthropic", "ollama",
                                        "+ Add a new provider"]
    assert ref == "opencode-go::m1"


def test_model_picker_without_keys_keeps_the_catalog_order(monkeypatch) -> None:
    seen = {}

    def fake_choose(options, title=""):
        seen.setdefault("provider_options", list(options))
        return 0

    monkeypatch.setattr(interactive, "choose", fake_choose)
    tracker = _FakeTracker([_FakeProvider("anthropic"), _FakeProvider("ollama")])

    interactive._pick_model_ref(tracker, "Primary model")

    assert seen["provider_options"] == ["anthropic", "ollama", "+ Add a new provider"]


def test_model_picker_offers_provider_creation_when_none_exists(monkeypatch) -> None:
    """A fresh install has no provider: the guided flow offers to create one
    inline instead of dead-ending the agent without a model."""
    tracker = _FakeTracker([])
    created = []

    def fake_create(t):
        created.append(True)
        t._providers.append(_FakeProvider("opencode-go", api_key="k"))
        return "opencode-go"

    monkeypatch.setattr(interactive, "_create_provider_guided", fake_create)
    monkeypatch.setattr(interactive, "confirm", lambda *a, **k: True)
    monkeypatch.setattr(interactive, "choose", lambda options, title="": 0)

    ref = interactive._pick_model_ref(tracker, "Primary model")

    assert created == [True]
    assert ref == "opencode-go::m1"


def test_model_picker_still_dead_ends_when_provider_creation_is_declined(monkeypatch) -> None:
    tracker = _FakeTracker([])
    paused = []

    monkeypatch.setattr(interactive, "_create_provider_guided",
                        lambda t: pytest.fail("must not create when declined"))
    monkeypatch.setattr(interactive, "confirm", lambda *a, **k: False)
    monkeypatch.setattr(interactive, "pause", lambda *a, **k: paused.append(True))

    assert interactive._pick_model_ref(tracker, "Primary model") is None
    assert paused == [True]


def test_model_picker_can_add_a_provider_from_the_list(monkeypatch) -> None:
    """The picker carries a "+ Add a new provider" entry: picking it runs the
    guided provider creation and re-loads the list instead of dropping the
    newcomer back to the main menu."""
    tracker = _FakeTracker([_FakeProvider("anthropic")])
    created = []
    provider_picks = [[1], [0]]  # provider list 1st: [anthropic, add] -> add;
                                # reloaded list: [aaa-gw (keyed), anthropic, add]

    def fake_create(t):
        created.append(True)
        t._providers.append(_FakeProvider("aaa-gw", api_key="k"))
        return "aaa-gw"

    def fake_choose(options, title=""):
        if title.endswith("Provider"):
            return provider_picks.pop(0)[0]
        return 0  # the model list

    monkeypatch.setattr(interactive, "_create_provider_guided", fake_create)
    monkeypatch.setattr(interactive, "choose", fake_choose)

    ref = interactive._pick_model_ref(tracker, "Primary model")

    assert created == [True]
    assert ref == "aaa-gw::m1"
