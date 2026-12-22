"""The create-agent flow ends by offering to start the API server.

Q25 friction: after the first agent existed with a model, apps and a provider
key, the newcomer was left in the menu - nothing said the agent needs the API
server to run a goal. The create follow-up now offers it, and only when the
server is not already answering on the configured host/port.
"""
from __future__ import annotations

import urllib.request

from cli_service import interactive


class _FakeConfigMgr:
    def __init__(self, cfg: dict | None = None) -> None:
        self.cfg = cfg or {}

    def get_all_config(self) -> dict:
        return dict(self.cfg)


class _FakeResp:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _FakeAgent:
    agent_id = "AGT1"
    name = "demo"


class _FakeAgentMgr:
    def list_agents(self):
        return []

    def create_agent(self, name, context_window, max_past_actions):
        return _FakeAgent()


def test_api_server_reachable_probes_the_local_health_endpoint(monkeypatch) -> None:
    seen = {}

    def fake_urlopen(url, timeout=None):
        seen["url"] = url
        seen["timeout"] = timeout
        return _FakeResp()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    ok, where = interactive._api_server_reachable(
        _FakeConfigMgr({"api_host": "0.0.0.0", "api_port": "4465"}))
    assert ok is True
    assert where == "0.0.0.0:4465"
    # 0.0.0.0 is not connectable - the probe must go to loopback
    assert seen["url"] == "http://127.0.0.1:4465/health"
    assert seen["timeout"]


def test_api_server_reachable_false_when_nothing_answers(monkeypatch) -> None:
    def fake_urlopen(url, timeout=None):
        raise OSError("connection refused")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    ok, where = interactive._api_server_reachable(_FakeConfigMgr())
    assert ok is False
    assert where == "0.0.0.0:4464"


def test_offer_server_start_skips_the_prompt_when_already_running(monkeypatch) -> None:
    monkeypatch.setattr(interactive, "_api_server_reachable",
                        lambda mgr: (True, "0.0.0.0:4464"))
    monkeypatch.setattr(interactive, "confirm",
                        lambda *a, **k: (_ for _ in ()).throw(
                            AssertionError("must not ask when the server runs")))
    infos: list[str] = []
    monkeypatch.setattr(interactive, "print_info", lambda msg: infos.append(msg))

    assert interactive._offer_server_start(_FakeConfigMgr()) is False
    assert infos and "already running" in infos[0]


def test_offer_server_start_returns_true_on_yes(monkeypatch) -> None:
    monkeypatch.setattr(interactive, "_api_server_reachable",
                        lambda mgr: (False, "0.0.0.0:4464"))
    asked: list[tuple[str, bool]] = []
    monkeypatch.setattr(interactive, "confirm",
                        lambda msg, default=True: asked.append((msg, default)) or True)
    hints: list[str] = []
    monkeypatch.setattr(interactive, "print_hint", lambda msg: hints.append(msg))

    assert interactive._offer_server_start(_FakeConfigMgr()) is True
    assert asked and asked[0][1] is True  # default yes
    assert any("Ctrl+C" in h for h in hints)


def test_offer_server_start_returns_false_on_no(monkeypatch) -> None:
    monkeypatch.setattr(interactive, "_api_server_reachable",
                        lambda mgr: (False, "0.0.0.0:4464"))
    monkeypatch.setattr(interactive, "confirm", lambda msg, default=True: False)
    hints: list[str] = []
    monkeypatch.setattr(interactive, "print_hint", lambda msg: hints.append(msg))

    assert interactive._offer_server_start(_FakeConfigMgr()) is False
    assert any("Start server" in h for h in hints)


def _drive_create_menu(monkeypatch, server_start: bool) -> bool:
    """Run the agents menu through one create + back, returning its result."""
    choices = iter([0, 12])
    answers = iter(["demo", "1000000", "128"])
    monkeypatch.setitem(interactive.CONFIG, "agent_mgr", _FakeAgentMgr())
    monkeypatch.setitem(interactive.CONFIG, "tracker", object())
    monkeypatch.setitem(interactive.CONFIG, "agent_app_mgr", None)
    monkeypatch.setitem(interactive.CONFIG, "config_mgr", _FakeConfigMgr())
    monkeypatch.setattr(interactive, "choose", lambda *a, **k: next(choices))
    monkeypatch.setattr(interactive, "ask", lambda *a, **k: next(answers))
    monkeypatch.setattr(interactive, "confirm", lambda *a, **k: True)
    monkeypatch.setattr(interactive, "_cli_record", lambda *a, **k: None)
    monkeypatch.setattr(interactive, "_link_primary_model", lambda *a, **k: None)
    monkeypatch.setattr(interactive, "_install_basic_apps", lambda *a, **k: [])
    monkeypatch.setattr(interactive, "_offer_server_start", lambda mgr: server_start)
    for name in ("print_header", "print_table", "print_success",
                 "print_warning", "print_empty", "pause"):
        monkeypatch.setattr(interactive, name, lambda *a, **k: None)
    return interactive.cmd_agents_menu()


def test_agents_menu_propagates_the_server_start(monkeypatch) -> None:
    assert _drive_create_menu(monkeypatch, server_start=True) is True


def test_agents_menu_returns_false_without_server_start(monkeypatch) -> None:
    assert _drive_create_menu(monkeypatch, server_start=False) is False
