"""The console can create a provider (`Add provider` in Provider Management).

Q25 friction: a human had no console path to create a provider at all - the
only way was the REST API (or editing the DB). The helper mirrors the API's
create defaults and its target validation (#183); these tests cover it.
"""
from __future__ import annotations

from cli_service import interactive


class _FakeProvider:
    def __init__(self, name: str) -> None:
        self.name = name


class _FakeTracker:
    def __init__(self, providers: list[_FakeProvider] | None = None) -> None:
        self.providers = providers or []
        self.saved: list = []

    def list_providers(self):
        return list(self.providers)

    def save_provider(self, rec):
        self.saved.append(rec)
        return rec


def _feed(monkeypatch, answers, secrets=(), confirms=()):
    q = list(answers)
    sq = list(secrets)
    cq = list(confirms)

    def fake_ask(message, *, default=None, validate=None, hint=""):
        value = q.pop(0) if q else ""
        return default if value is None else value

    def fake_secret(message, *, hint=""):
        return sq.pop(0) if sq else ""

    def fake_confirm(message, *, default=True, hint=""):
        return cq.pop(0) if cq else default

    monkeypatch.setattr(interactive, "ask", fake_ask)
    monkeypatch.setattr(interactive, "ask_secret", fake_secret)
    monkeypatch.setattr(interactive, "confirm", fake_confirm)


def test_add_provider_saves_models_key_and_header(monkeypatch) -> None:
    _feed(monkeypatch,
          answers=["opencode-go", "https://opencode.ai/zen/go/v1", None,
                   "iceman-contributor-free, beam-contributor", "x-opencode-session"],
          secrets=["sk-test-key", "e3188bf7-uuid"],
          confirms=[True])
    tracker = _FakeTracker()

    name = interactive._create_provider_guided(tracker)

    assert name == "opencode-go"
    assert len(tracker.saved) == 1
    rec = tracker.saved[0]
    assert rec.name == "opencode-go"
    assert rec.base_url == "https://opencode.ai/zen/go/v1"
    assert rec.endpoint_path == "/chat/completions"
    assert rec.models == {"iceman-contributor-free": "iceman-contributor-free",
                          "beam-contributor": "beam-contributor"}
    assert rec.api_key == "sk-test-key"
    assert rec.headers_template == {"x-opencode-session": "e3188bf7-uuid"}
    assert rec.auth_type == "bearer"
    assert rec.active_models == {}
    # same body template as POST /providers, so the console record is complete
    from endpoint.providers import DEFAULT_BODY_TEMPLATE
    assert rec.body_template == DEFAULT_BODY_TEMPLATE


def test_add_provider_without_header(monkeypatch) -> None:
    _feed(monkeypatch, answers=["solo", "https://api.example.com/v1", "/chat/completions",
                                "m1"], secrets=[""], confirms=[False])
    tracker = _FakeTracker()

    assert interactive._create_provider_guided(tracker) == "solo"
    assert tracker.saved[0].headers_template == {}


def test_add_provider_refuses_a_duplicate_name(monkeypatch) -> None:
    _feed(monkeypatch, answers=["taken"])
    tracker = _FakeTracker([_FakeProvider("taken")])

    assert interactive._create_provider_guided(tracker) is None
    assert tracker.saved == []


def test_add_provider_refuses_an_invalid_target(monkeypatch) -> None:
    # an absolute endpoint_path on another host is the #183 SSRF shape
    _feed(monkeypatch, answers=["bad", "https://opencode.ai/zen/go/v1",
                                "https://evil.example/x"])
    tracker = _FakeTracker()

    assert interactive._create_provider_guided(tracker) is None
    assert tracker.saved == []


def test_add_provider_requires_at_least_one_model(monkeypatch) -> None:
    _feed(monkeypatch, answers=["nomodel", "https://api.example.com", None, " , "])
    tracker = _FakeTracker()

    assert interactive._create_provider_guided(tracker) is None
    assert tracker.saved == []


def test_provider_menu_offers_add_provider() -> None:
    import inspect
    src = inspect.getsource(interactive.cmd_providers_menu)
    assert '"Add provider"' in src
