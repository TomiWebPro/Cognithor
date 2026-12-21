"""Provider liveness probes must not fail a reachable model (Q20 F4).

``test_model`` / ``check_status`` send one tiny chat and used to require
``usage.output_tokens == 1`` exactly, with ``max_tokens=1``. A reachable model
that spends the cap on reasoning (opencode-go free rungs emit 16-64 tokens for
a trivial ping) was reported ``available: false`` ("Expected 1 token, got 16")
- a false negative that cost a fresh deployment three failed runs before the
check was ignored (Q20 F4).

Availability is now "the endpoint answered and accounted >=1 output token",
and the probe asks for ``max_tokens=64`` so a reasoning model can actually
answer. No network here - a stub provider instance is injected.
"""

from __future__ import annotations

from endpoint.manager import EndpointManager
from endpoint.models import ProviderRecord
from endpoint.providers import UsageInfo

NAME = "probe-provider"
MODEL = "probe-model"


class _NullLog:
    def error(self, *args, **kwargs):
        pass

    def info(self, *args, **kwargs):
        pass

    def normal_operation(self, *args, **kwargs):
        pass

    def warning(self, *args, **kwargs):
        pass

    def notify(self, *args, **kwargs):
        pass


class _StubTracker:
    def __init__(self, record: ProviderRecord) -> None:
        self.record = record

    def get_provider(self, name: str) -> ProviderRecord:
        return self.record

    def save_provider(self, record: ProviderRecord) -> None:
        pass


class _FixedProvider:
    """Answers with a fixed usage; records the model/max_tokens the probe sent."""

    def __init__(self, output_tokens: int) -> None:
        self.output_tokens = output_tokens
        self.max_tokens_seen: list = []
        self.models_seen: list = []

    def chat(self, messages, model=None, max_tokens=None):
        self.max_tokens_seen.append(max_tokens)
        self.models_seen.append(model)
        return "hello", UsageInfo(input_tokens=5,
                                  output_tokens=self.output_tokens)

    def close(self) -> None:
        pass


def _manager(provider: _FixedProvider, record: ProviderRecord | None = None) -> EndpointManager:
    record = record or ProviderRecord(
        name=NAME,
        models={MODEL: MODEL},
        active_models={MODEL: False},
        is_active=False,
    )
    mgr = EndpointManager(tracker=_StubTracker(record), log_service=_NullLog(),
                          settings=object())
    mgr._instances[NAME] = provider
    return mgr


def test_model_over_cap_answer_is_still_available() -> None:
    """Q20 F4: 16 output tokens means the model is reachable, not dead."""
    provider = _FixedProvider(output_tokens=16)
    mgr = _manager(provider)
    result = mgr.test_model(NAME, MODEL)
    assert result["available"] is True
    assert result["output_tokens"] == 16
    assert not result.get("error")
    assert provider.max_tokens_seen == [64]


def test_model_exact_one_token_is_available() -> None:
    mgr = _manager(_FixedProvider(output_tokens=1))
    assert mgr.test_model(NAME, MODEL)["available"] is True


def test_model_zero_tokens_is_unavailable() -> None:
    mgr = _manager(_FixedProvider(output_tokens=0))
    result = mgr.test_model(NAME, MODEL)
    assert result["available"] is False
    assert "at least 1 token" in (result.get("error") or "")


def test_check_status_over_cap_answer_is_available() -> None:
    mgr = _manager(_FixedProvider(output_tokens=16))
    status = mgr.check_status(NAME)
    assert status.available is True
    assert not status.error


def test_check_status_zero_tokens_is_unavailable() -> None:
    mgr = _manager(_FixedProvider(output_tokens=0))
    status = mgr.check_status(NAME)
    assert status.available is False
    assert status.error


def test_check_status_sends_a_registered_model() -> None:
    """opencode-go 400s without a model name - the status ping must send one."""
    provider = _FixedProvider(output_tokens=16)
    mgr = _manager(provider)
    assert mgr.check_status(NAME).available is True
    assert provider.models_seen == [MODEL]


def test_check_status_prefers_the_active_model() -> None:
    record = ProviderRecord(
        name=NAME,
        models={"first-model": "First", "active-model": "Active"},
        active_models={"first-model": False, "active-model": True},
        is_active=True,
    )
    provider = _FixedProvider(output_tokens=16)
    mgr = _manager(provider, record)
    assert mgr.check_status(NAME).available is True
    assert provider.models_seen == ["active-model"]


def test_check_status_without_models_sends_none() -> None:
    """Backwards compatible: no registered models -> no model in the ping."""
    record = ProviderRecord(name=NAME, models={}, active_models={})
    provider = _FixedProvider(output_tokens=16)
    mgr = _manager(provider, record)
    assert mgr.check_status(NAME).available is True
    assert provider.models_seen == [None]
