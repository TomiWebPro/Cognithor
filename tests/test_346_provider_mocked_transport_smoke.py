"""Provider transport smoke: mocked httpx transport, no network (#346).

Issue #346 asks for mocked-transport provider tests. This smoke drives the
real `endpoint.providers.HttpProvider.chat` and
`endpoint.manager.EndpointManager.chat_with_fallback` against an
`httpx.MockTransport` (swapped in via `_build_client`; no sockets):

- observe what the provider SENDS: body-template substitution
  (`model`, `messages_json`, `temperature`, `max_tokens`, `system_prompt`),
  auth header, content type, target URL;
- observe what the provider RETURNS: content extracted from
  `response_content_path`, usage parsed from `response_usage_*_path`, cost;
- observe error propagation on HTTP 500;
- observe `chat_with_fallback` skipping a failing provider for a healthy one.

No api_service/core edits; no issue status flips.
"""

from __future__ import annotations

import json

import httpx
import pytest

from endpoint.database import Tracker
from endpoint.manager import EndpointManager
from endpoint.models import Message, ProviderRecord
from endpoint.providers import HttpProvider
from log_service import LogService
from log_service.database import LogDatabase

BODY_TEMPLATE = (
    '{"model": "${model}", "messages": ${messages_json}, '
    '"temperature": ${temperature}, "max_tokens": ${max_tokens}, '
    '"system": "${system_prompt}"}'
)


def _log(tmp_path) -> LogService:
    return LogService(database=LogDatabase(db_path=tmp_path / "logs.db"))


def _record(name: str = "mock", **overrides) -> ProviderRecord:
    base = dict(
        name=name,
        api_key="secret-key",
        base_url="https://llm.example.test",
        endpoint_path="/v1/chat/completions",
        auth_type="bearer",
        body_template=BODY_TEMPLATE,
        response_content_path="choices.0.message.content",
        response_usage_input_path="usage.prompt_tokens",
        response_usage_output_path="usage.completion_tokens",
        response_usage_cost_path="usage.cost",
    )
    base.update(overrides)
    return ProviderRecord(**base)


def _patch_transport(monkeypatch, provider: HttpProvider, handler) -> None:
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        provider,
        "_build_client",
        lambda: httpx.Client(base_url=provider.record.base_url, transport=transport),
    )


def test_request_template_auth_and_usage_observed(tmp_path, monkeypatch) -> None:
    provider = HttpProvider(_record(), log_service=_log(tmp_path))
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["json"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "hello from mock"}}],
                "usage": {"prompt_tokens": 11, "completion_tokens": 7, "cost": 0.002},
            },
        )

    _patch_transport(monkeypatch, provider, handler)

    content, usage = provider.chat(
        [
            Message(role="system", content="be terse"),
            Message(role="user", content="hi"),
        ],
        model="m1",
        temperature=0.3,
        max_tokens=99,
    )

    # What was sent on the wire.
    assert captured["url"] == "https://llm.example.test/v1/chat/completions"
    assert captured["headers"]["authorization"] == "Bearer secret-key"
    assert captured["headers"]["content-type"] == "application/json"
    body = captured["json"]
    assert body["model"] == "m1"
    assert body["messages"] == [{"role": "user", "content": "hi"}]
    assert body["temperature"] == 0.3
    assert body["max_tokens"] == 99
    assert body["system"] == "be terse"

    # What came back.
    assert content == "hello from mock"
    assert usage.input_tokens == 11
    assert usage.output_tokens == 7
    assert usage.cost == 0.002
    assert usage.model == "m1"

    provider.close()


def test_http_500_propagates(tmp_path, monkeypatch) -> None:
    provider = HttpProvider(_record(), log_service=_log(tmp_path))
    _patch_transport(
        monkeypatch,
        provider,
        lambda request: httpx.Response(500, json={"error": "boom"}),
    )

    with pytest.raises(httpx.HTTPStatusError):
        provider.chat([Message(role="user", content="hi")], model="m1")

    provider.close()


def test_chat_with_fallback_skips_failing_provider(tmp_path, monkeypatch) -> None:
    log = _log(tmp_path)
    tracker = Tracker(
        db_path=tmp_path / "providers.db",
        use_encryption=False,
        log_service=log,
    )
    tracker._svc.execute("DELETE FROM providers")  # drop seeded defaults
    tracker.save_provider(_record(name="bad", base_url="https://bad.example.test"))
    tracker.save_provider(_record(name="good", base_url="https://good.example.test"))

    manager = EndpointManager(tracker=tracker, log_service=log)

    bad = HttpProvider(_record(name="bad", base_url="https://bad.example.test"), log_service=log)
    good = HttpProvider(_record(name="good", base_url="https://good.example.test"), log_service=log)
    _patch_transport(monkeypatch, bad, lambda request: httpx.Response(500, json={"error": "down"}))
    _patch_transport(
        monkeypatch,
        good,
        lambda request: httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "fallback answer"}}],
                "usage": {"prompt_tokens": 3, "completion_tokens": 2},
            },
        ),
    )
    # Pre-populate the instance cache; no real transport is ever built.
    manager._instances["bad"] = bad
    manager._instances["good"] = good

    content, usage, provider_name = manager.chat_with_fallback(
        [Message(role="user", content="hi")], preferred="bad", model="m1"
    )

    assert provider_name == "good", "fallback must skip the failing provider"
    assert content == "fallback answer"
    assert usage.input_tokens == 3
    assert usage.output_tokens == 2

    manager.close()
