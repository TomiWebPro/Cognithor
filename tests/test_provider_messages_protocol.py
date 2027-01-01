"""Anthropic providers speak the Messages protocol without a per-model route.

The catalog sync stores routes only for models that differ from the provider's
own endpoint, so an Anthropic provider has none. ``chat()`` used to read that
as chat-completions: the reply came back empty, with no tokens and no cost.
"""

from __future__ import annotations

import json

import httpx
import pytest

from endpoint.database import DEFAULT_PROVIDERS, Tracker
from endpoint.models import Message, ProviderRecord
from endpoint.provider_sync import provider_record_from_catalog
from endpoint.providers import HttpProvider, endpoint_protocol
from log_service import LogService
from log_service.database import LogDatabase

MESSAGES = [
    Message(role="system", content='Answer with "yes"\nor no.'),
    Message(role="user", content="hi"),
]


def _catalog() -> dict:
    return {"anthropic": {
        "id": "anthropic", "name": "Anthropic", "npm": "@ai-sdk/anthropic",
        "models": {
            "claude-new": {"id": "claude-new", "temperature": False, "cost": {"input": 4, "output": 20}},
            "claude-old": {"id": "claude-old", "temperature": True, "cost": {"input": 1, "output": 5}},
        },
    }}


def _reply(request: httpx.Request) -> httpx.Response:
    # Current models think by default, so text is not the first block.
    return httpx.Response(200, json={
        "content": [
            {"type": "thinking", "thinking": "", "signature": "sig"},
            {"type": "text", "text": "yes"},
        ],
        "usage": {"input_tokens": 2000, "output_tokens": 100},
    })


def _refuse_temperature(request: httpx.Request) -> httpx.Response:
    if "temperature" in json.loads(request.content):
        return httpx.Response(400, json={"type": "error", "error": {
            "type": "invalid_request_error",
            "message": "`temperature` is deprecated for this model.",
        }})
    return _reply(request)


def _provider(record: ProviderRecord, tmp_path, handler=_reply) -> tuple[HttpProvider, list]:
    sent: list[httpx.Request] = []

    def transport(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return handler(request)

    log = LogService(database=LogDatabase(db_path=tmp_path / "logs.db"))
    provider = HttpProvider(record, log_service=log)
    provider._build_client = lambda: httpx.Client(
        base_url=record.base_url, transport=httpx.MockTransport(transport),
    )
    return provider, sent


def _built_in() -> ProviderRecord:
    return next(p for p in DEFAULT_PROVIDERS if p.name == "anthropic")


def test_catalog_provider_gets_reply_tokens_and_cost_after_being_saved(tmp_path) -> None:
    log = LogService(database=LogDatabase(db_path=tmp_path / "tracker_logs.db"))
    tracker = Tracker(db_path=tmp_path / "endpoint.db", use_encryption=False, log_service=log)
    tracker.save_provider(provider_record_from_catalog("anthropic", _catalog(), api_key="secret-key"))
    record = tracker.get_provider("anthropic")
    assert record.model_routes == {}

    provider, sent = _provider(record, tmp_path)
    content, usage = provider.chat(MESSAGES, model="claude-new")

    assert content == "yes"
    assert (usage.input_tokens, usage.output_tokens) == (2000, 100)
    assert usage.cost == pytest.approx((2000 * 4 + 100 * 20) / 1_000_000)
    assert str(sent[0].url) == "https://api.anthropic.com/v1/messages"
    assert sent[0].headers["x-api-key"] == "secret-key"
    assert sent[0].headers["anthropic-version"] == "2023-06-01"
    body = json.loads(sent[0].content)
    assert body["system"] == MESSAGES[0].content
    assert body["messages"] == [{"role": "user", "content": "hi"}]


def test_catalog_mark_decides_whether_temperature_is_sent(tmp_path) -> None:
    record = provider_record_from_catalog("anthropic", _catalog(), api_key="secret-key")
    provider, sent = _provider(record, tmp_path)
    provider.chat(MESSAGES, model="claude-new", temperature=0.3)
    provider.chat(MESSAGES, model="claude-old", temperature=0.3)
    new, old = (json.loads(request.content) for request in sent)
    assert "temperature" not in new
    assert old["temperature"] == 0.3


def test_built_in_provider_reads_text_behind_a_thinking_block(tmp_path) -> None:
    provider, sent = _provider(_built_in(), tmp_path)
    content, usage = provider.chat(MESSAGES, model="claude-old")
    assert content == "yes"
    assert usage.output_tokens == 100
    # Quotes and line breaks in the system prompt used to break the request.
    assert json.loads(sent[0].content)["system"] == MESSAGES[0].content


@pytest.mark.parametrize("max_retries", [0, 3])
def test_unmarked_model_is_asked_again_without_temperature(tmp_path, max_retries) -> None:
    record = provider_record_from_catalog("anthropic", _catalog(), api_key="secret-key")
    record.model_pricing = {}
    record.max_retries = max_retries
    provider, sent = _provider(record, tmp_path, _refuse_temperature)

    assert provider.chat(MESSAGES, model="claude-new")[0] == "yes"
    assert len(sent) == 2
    # Remembered, so the next turn costs one request.
    assert provider.chat(MESSAGES, model="claude-new")[0] == "yes"
    assert len(sent) == 3


def test_other_bad_requests_are_not_repeated(tmp_path) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": {"message": "max_tokens is too large"}})

    record = provider_record_from_catalog("anthropic", _catalog(), api_key="secret-key")
    provider, sent = _provider(record, tmp_path, refuse)
    with pytest.raises(httpx.HTTPStatusError, match="max_tokens is too large"):
        provider.chat(MESSAGES, model="claude-old")
    assert len(sent) == 1


@pytest.mark.parametrize("own", [
    {"body_template": '{"model": "${model}", "messages": ${messages_json}, "max_tokens": 7, "own": true}'},
    {"response_content_path": "content.1.text"},
])
def test_provider_with_its_own_template_keeps_it(tmp_path, own) -> None:
    record = ProviderRecord(**{
        "name": "mine",
        "base_url": "https://llm.example.test/v1",
        "endpoint_path": "/messages",
        "body_template": _built_in().body_template,
        "response_content_path": "content.1.text",
        "response_usage_input_path": "usage.input_tokens",
        "response_usage_output_path": "usage.output_tokens",
        **own,
    })
    provider, sent = _provider(record, tmp_path)
    content, usage = provider.chat([Message(role="user", content="hi")], model="m")
    assert (content, usage.output_tokens) == ("yes", 100)
    body = json.loads(sent[0].content)
    assert body.get("own") is True if "body_template" in own else body["system"] == ""


@pytest.mark.parametrize(("path", "protocol"), [
    ("/messages", "messages"),
    ("/v1/messages/", "messages"),
    ("/responses", "responses"),
    ("/chat/completions", "chat-completions"),
    ("/api/chat", "chat-completions"),
    (None, "chat-completions"),
])
def test_endpoint_protocol(path, protocol) -> None:
    assert endpoint_protocol(path) == protocol


def _like_a_new_openai_model(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content)
    if "max_tokens" in body:
        return httpx.Response(400, json={"error": {"message": (
            "Unsupported parameter: 'max_tokens' is not supported with this model. "
            "Use 'max_completion_tokens' instead.")}})
    if "temperature" in body:
        return httpx.Response(400, json={"error": {"message": (
            "Unsupported value: 'temperature' does not support 0.3 with this model.")}})
    return httpx.Response(200, json={
        "choices": [{"message": {"content": "yes"}}], "usage": {"prompt_tokens": 3, "completion_tokens": 2}})


def test_new_openai_models_are_asked_the_way_they_want_it(tmp_path) -> None:
    openai = next(p for p in DEFAULT_PROVIDERS if p.name == "openai")
    provider, sent = _provider(openai, tmp_path, _like_a_new_openai_model)
    assert provider.chat(MESSAGES, model="by-hand", temperature=0.3, max_tokens=90)[0] == "yes"
    assert len(sent) == 3
    provider.chat(MESSAGES, model="by-hand", temperature=0.3, max_tokens=90)
    last = json.loads(sent[-1].content)
    # Once learned, it is right at the first try.
    assert len(sent) == 4 and last["max_completion_tokens"] == 90
    provider.chat(MESSAGES, model="gpt-6.3-astra", temperature=0.3, max_tokens=90)
    assert "temperature" not in json.loads(sent[4].content)
