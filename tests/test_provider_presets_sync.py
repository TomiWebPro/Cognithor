"""Offline tests for built-in OpenCode / Command Code provider sync."""

from __future__ import annotations

import json

import httpx

from endpoint.models import Message, ProviderRecord
from endpoint.provider_sync import (
    PRESETS,
    is_syncable,
    parse_commandcode_catalog,
    parse_opencode_catalog,
    sync_provider_models,
)
from endpoint.providers import HttpProvider


def _opencode_catalog() -> dict:
    return {
        "object": "list",
        "data": [
            {
                "id": "deepseek-v4.1-flash",
                "name": "DeepSeek V4.1 Flash",
                "type": "chat",
                "api": {"chat-completions": {"base_url": "https://opencode.ai/inference/openai/v1"}},
                "limit": {"context": 1000000},
                "cost": {"text": {"input": {"price": 0.12, "cache": {"read": 0.006}},
                                  "output": {"price": 0.48}}},
            },
            {
                "id": "gpt-5.2",
                "name": "GPT-5.2",
                "type": "chat",
                "api": {"responses": {"base_url": "https://opencode.ai/inference/openai/v1"}},
                "limit": {"context": 400000},
                "cost": {"text": {"input": {"price": 1.75}, "output": {"price": 14}}},
            },
            {
                "id": "claude-sonnet-4-6",
                "name": "Claude Sonnet 4.6",
                "type": "chat",
                "api": {"messages": {"base_url": "https://opencode.ai/inference/anthropic/v1"}},
                "cost": {"text": {"input": {"price": 3}, "output": {"price": 15}}},
            },
            {
                "id": "text-embedding-3-small",
                "type": "embedding",
                "api": {"embeddings": {"base_url": "https://opencode.ai/inference/openai/v1"}},
            },
        ],
    }


def _commandcode_catalog() -> dict:
    return {
        "object": "list",
        "data": [
            {"id": "deepseek-v4.1-flash", "name": "DeepSeek V4.1 Flash",
             "context_length": 1000000, "supported_endpoints": ["/chat/completions", "/responses"]},
            {"id": "claude-sonnet-5-6", "name": "Claude Sonnet 5.6",
             "context_length": 1000000, "supported_endpoints": ["/messages"]},
            {"id": "jev", "name": "Jev", "supported_endpoints": ["/systemone"]},
        ],
    }


def test_presets_include_opencode_and_commandcode() -> None:
    assert is_syncable("opencode")
    assert is_syncable("commandcode")
    assert is_syncable("opencode-go")
    assert PRESETS["commandcode"]["needs_session_id"] is True


def test_parse_opencode_catalog_models_pricing_and_routes() -> None:
    parsed = parse_opencode_catalog(_opencode_catalog(), PRESETS["opencode"]["base_url"])
    assert set(parsed["models"]) == {"deepseek-v4.1-flash", "gpt-5.2", "claude-sonnet-4-6"}
    assert parsed["model_pricing"]["deepseek-v4.1-flash"]["input"] == 0.12
    assert parsed["model_pricing"]["deepseek-v4.1-flash"]["cache_read"] == 0.006
    assert parsed["model_pricing"]["deepseek-v4.1-flash"]["context"] == 1000000
    # chat-completions on the default base needs no route entry.
    assert "deepseek-v4.1-flash" not in parsed["model_routes"]
    assert parsed["model_routes"]["gpt-5.2"] == {
        "protocol": "responses",
        "base_url": "https://opencode.ai/inference/openai/v1",
        "endpoint_path": "/responses",
    }
    assert parsed["model_routes"]["claude-sonnet-4-6"]["protocol"] == "messages"
    assert parsed["model_routes"]["claude-sonnet-4-6"]["base_url"].endswith("/anthropic/v1")


def test_parse_commandcode_catalog_joins_models_dev_and_global_fallback() -> None:
    models_dev = {
        "commandcode": {
            "models": {
                "deepseek-v4.1-flash": {
                    "name": "DeepSeek V4.1 Flash",
                    "cost": {"input": 0.15, "output": 0.6},
                },
            },
        },
        "azure": {
            "models": {
                "claude-sonnet-5-6": {
                    "name": "Claude Sonnet 5.6",
                    "cost": {"input": 2, "output": 10},
                },
            },
        },
    }
    parsed = parse_commandcode_catalog(_commandcode_catalog(), models_dev)
    assert set(parsed["models"]) == {"deepseek-v4.1-flash", "claude-sonnet-5-6"}
    assert parsed["model_pricing"]["deepseek-v4.1-flash"]["input"] == 0.15
    # Missing from the commandcode block -> resolved via global exact-id lookup.
    assert parsed["model_pricing"]["claude-sonnet-5-6"]["output"] == 10.0
    assert "deepseek-v4.1-flash" not in parsed["model_routes"]
    assert parsed["model_routes"]["claude-sonnet-5-6"]["protocol"] == "messages"


def test_sync_uses_injected_fetcher_and_sets_session_header() -> None:
    record = ProviderRecord(name="commandcode", api_key="cmd-key")
    calls = []

    def fake_fetch(url, headers, timeout):
        calls.append(url)
        if url == PRESETS["commandcode"]["catalog_url"]:
            return _commandcode_catalog()
        return {
            "commandcode": {"models": {"deepseek-v4.1-flash": {"cost": {"input": 0.15, "output": 0.6}}}},
            "azure": {"models": {"claude-sonnet-5-6": {"cost": {"input": 2, "output": 10}}}},
        }

    summary = sync_provider_models(record, fetch_json=fake_fetch)
    assert summary["models"] == 2
    assert summary["priced"] == 2
    assert record.headers_template.get("CommandCode-Session-Id")
    assert record.models == {"deepseek-v4.1-flash": "deepseek-v4.1-flash", "claude-sonnet-5-6": "claude-sonnet-5-6"}
    assert "claude-sonnet-5-6" in record.model_routes


def test_http_provider_routes_protocols_and_estimates_cost() -> None:
    record = ProviderRecord(
        name="opencode",
        api_key="k",
        base_url="https://opencode.ai/inference/openai/v1",
        endpoint_path="/chat/completions",
        auth_type="bearer",
        body_template='{"model": "${model}", "messages": ${messages_json}, "temperature": ${temperature}, "max_tokens": ${max_tokens}}',
        response_content_path="choices.0.message.content",
        response_usage_input_path="usage.prompt_tokens",
        response_usage_output_path="usage.completion_tokens",
        response_usage_cost_path="usage.cost",
        model_pricing={
            "chat-model": {"input": 2.0, "output": 10.0},
            "resp-model": {"input": 3.0, "output": 15.0},
            "msg-model": {"input": 1.0, "output": 5.0},
        },
        model_routes={
            "resp-model": {"protocol": "responses",
                           "base_url": "https://opencode.ai/inference/openai/v1",
                           "endpoint_path": "/responses"},
            "msg-model": {"protocol": "messages",
                          "base_url": "https://opencode.ai/inference/anthropic/v1",
                          "endpoint_path": "/messages"},
        },
    )
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        if seen["url"].endswith("/responses"):
            return httpx.Response(200, json={
                "output": [{"content": [{"type": "output_text", "text": "resp answer"}]}],
                "usage": {"input_tokens": 1000, "output_tokens": 100},
            })
        if seen["url"].endswith("/messages"):
            return httpx.Response(200, json={
                "content": [{"type": "thinking", "thinking": "hmm"},
                            {"type": "text", "text": "msg answer"}],
                "usage": {"input_tokens": 2000, "output_tokens": 200},
            })
        return httpx.Response(200, json={
            "choices": [{"message": {"content": "chat answer"}}],
            "usage": {"prompt_tokens": 500, "completion_tokens": 50},
        })

    provider = HttpProvider(record)
    transport = httpx.MockTransport(handler)
    provider._build_client = lambda: httpx.Client(base_url=record.base_url, transport=transport)

    content, usage = provider.chat([Message(role="user", content="hi")], model="chat-model")
    assert content == "chat answer"
    assert abs(usage.cost - (500 * 2.0 + 50 * 10.0) / 1_000_000) < 1e-12

    content, usage = provider.chat([Message(role="user", content="hi")], model="resp-model")
    assert content == "resp answer"
    assert seen["url"] == "https://opencode.ai/inference/openai/v1/responses"
    assert seen["body"]["input"] == "hi"
    assert abs(usage.cost - (1000 * 3.0 + 100 * 15.0) / 1_000_000) < 1e-12

    content, usage = provider.chat(
        [Message(role="system", content="be nice"), Message(role="user", content="hi")],
        model="msg-model",
    )
    assert content == "msg answer"
    assert seen["url"] == "https://opencode.ai/inference/anthropic/v1/messages"
    assert seen["body"]["system"] == "be nice"
    assert seen["body"]["messages"] == [{"role": "user", "content": "hi"}]
    assert abs(usage.cost - (2000 * 1.0 + 200 * 5.0) / 1_000_000) < 1e-12
