"""Connection Info can change the API port (Q22/F2).

The displayed port used to be read-only: the only way to move the server to
another port was a sqlite3 UPDATE on api_config. The console now offers the
change inline, validates it, and warns that a running server keeps its old
binding.
"""
from __future__ import annotations

from cli_service import interactive


class _FakeConfigMgr:
    def __init__(self, cfg: dict | None = None) -> None:
        self.cfg = dict(cfg or {"api_host": "0.0.0.0", "api_port": "4464"})
        self.writes: list[tuple[str, str]] = []

    def get_all_config(self) -> dict:
        return dict(self.cfg)

    def set_config(self, key: str, value: str) -> None:
        self.writes.append((key, value))
        self.cfg[key] = value


def test_port_prompt_keeps_the_current_port_by_default(monkeypatch) -> None:
    mgr = _FakeConfigMgr()
    asked: list[tuple[str, bool]] = []
    monkeypatch.setattr(
        interactive, "confirm",
        lambda msg, default=True: asked.append((msg, default)) or False)

    assert interactive._prompt_api_port_change(mgr) == "4464"
    assert mgr.writes == []
    assert asked and asked[0][1] is False  # default no
    assert "4464" in asked[0][0]


def test_port_prompt_writes_a_valid_port(monkeypatch) -> None:
    mgr = _FakeConfigMgr()
    monkeypatch.setattr(interactive, "confirm", lambda *a, **k: True)
    monkeypatch.setattr(interactive, "ask", lambda *a, **k: "4471")
    monkeypatch.setattr(interactive, "_api_server_reachable",
                        lambda m: (False, "0.0.0.0:4464"))

    assert interactive._prompt_api_port_change(mgr) == "4471"
    assert mgr.writes == [("api_port", "4471")]


def test_port_prompt_rejects_an_out_of_range_port(monkeypatch) -> None:
    mgr = _FakeConfigMgr()
    errors: list[str] = []
    monkeypatch.setattr(interactive, "confirm", lambda *a, **k: True)
    monkeypatch.setattr(interactive, "ask", lambda *a, **k: "70000")
    monkeypatch.setattr(interactive, "print_error", lambda msg: errors.append(msg))

    assert interactive._prompt_api_port_change(mgr) == "4464"
    assert mgr.writes == []
    assert errors


def test_port_prompt_rejects_a_non_numeric_port(monkeypatch) -> None:
    mgr = _FakeConfigMgr()
    errors: list[str] = []
    monkeypatch.setattr(interactive, "confirm", lambda *a, **k: True)
    monkeypatch.setattr(interactive, "ask", lambda *a, **k: "http")
    monkeypatch.setattr(interactive, "print_error", lambda msg: errors.append(msg))

    assert interactive._prompt_api_port_change(mgr) == "4464"
    assert mgr.writes == []
    assert errors


def test_port_prompt_warns_restart_only_when_a_server_answers(monkeypatch) -> None:
    mgr = _FakeConfigMgr()
    hints: list[str] = []
    monkeypatch.setattr(interactive, "confirm", lambda *a, **k: True)
    monkeypatch.setattr(interactive, "ask", lambda *a, **k: "4471")
    monkeypatch.setattr(interactive, "_api_server_reachable",
                        lambda m: (True, "0.0.0.0:4464"))
    monkeypatch.setattr(interactive, "print_hint", lambda msg: hints.append(msg))

    assert interactive._prompt_api_port_change(mgr) == "4471"
    assert any("Restart" in h for h in hints)


def test_port_prompt_no_restart_hint_when_nothing_answers(monkeypatch) -> None:
    mgr = _FakeConfigMgr()
    hints: list[str] = []
    monkeypatch.setattr(interactive, "confirm", lambda *a, **k: True)
    monkeypatch.setattr(interactive, "ask", lambda *a, **k: "4471")
    monkeypatch.setattr(interactive, "_api_server_reachable",
                        lambda m: (False, "0.0.0.0:4464"))
    monkeypatch.setattr(interactive, "print_hint", lambda msg: hints.append(msg))

    interactive._prompt_api_port_change(mgr)
    assert hints == []
