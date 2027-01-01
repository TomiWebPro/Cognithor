"""Offline tests for built-in OpenCode / Command Code provider sync."""

from __future__ import annotations

import json

import httpx

from endpoint.models import Message, ProviderRecord
from endpoint.provider_sync import (
    MODELS_DEV_URL,
    PRESETS,
    apply_preset,
    catalog_provider_spec,
    catalog_providers,
    ensure_session_headers,
    fetch_provider_catalog,
    is_syncable,
    parse_commandcode_catalog,
    parse_models_dev_catalog,
    parse_opencode_catalog,
    provider_record_from_catalog,
    rank_catalog_providers,
    search_catalog_providers,
    sync_provider_models,
)
from endpoint.providers import DEFAULT_MAX_TOKENS, HttpProvider
from log_service import LogDatabase, LogService


def _local_log(tmp_path):
    """Keep provider tests independent of the repo data/ encryption state."""
    return LogService(database=LogDatabase(db_path=tmp_path / "logs.db"))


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


def test_http_provider_routes_protocols_and_estimates_cost(tmp_path) -> None:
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

    provider = HttpProvider(record, log_service=_local_log(tmp_path))
    transport = httpx.MockTransport(handler)
    provider._build_client = lambda: httpx.Client(base_url=record.base_url, transport=transport)

    content, usage = provider.chat([Message(role="user", content="hi")], model="chat-model")
    assert content == "chat answer"
    assert abs(usage.cost - (500 * 2.0 + 50 * 10.0) / 1_000_000) < 1e-12

    content, usage = provider.chat([Message(role="user", content="hi")], model="resp-model")
    assert content == "resp answer"
    assert seen["url"] == "https://opencode.ai/inference/openai/v1/responses"
    assert seen["body"]["input"] == "hi"
    assert seen["body"]["store"] is False
    assert seen["body"]["max_output_tokens"] == DEFAULT_MAX_TOKENS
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

def _models_dev_catalog() -> dict:
    return {
        "anthropic": {
            "id": "anthropic",
            "name": "Anthropic",
            "npm": "@ai-sdk/anthropic",
            "env": ["ANTHROPIC_API_KEY"],
            "models": {
                "claude-sonnet-4-6": {
                    "id": "claude-sonnet-4-6",
                    "name": "Claude Sonnet 4.6",
                    "limit": {"context": 1000000},
                    "cost": {"input": 3, "output": 15, "cache_read": 0.3},
                },
                "claude-embed": {
                    "id": "claude-embed",
                    "name": "Claude Embed",
                    "type": "embedding",
                    "cost": {"input": 0.1},
                },
            },
        },
        "deepseek": {
            "id": "deepseek",
            "name": "DeepSeek",
            "npm": "@ai-sdk/openai-compatible",
            "api": "https://api.deepseek.com/",
            "env": ["DEEPSEEK_API_KEY"],
            "models": {
                "deepseek-v4.1-flash": {
                    "id": "deepseek-v4.1-flash",
                    "name": "DeepSeek V4.1 Flash",
                    "cost": {"input": 0.15, "output": 0.6},
                },
                "deepseek-messages": {
                    "id": "deepseek-messages",
                    "name": "DeepSeek Messages",
                    "provider": {
                        "npm": "@ai-sdk/anthropic",
                        "api": "https://api.deepseek.com/anthropic/v1",
                    },
                    "cost": {"input": 1, "output": 2},
                },
                "deepseek-google": {
                    "id": "deepseek-google",
                    "name": "Gemini via SDK",
                    "provider": {"npm": "@ai-sdk/google"},
                },
            },
        },
        "groq": {
            "id": "groq",
            "name": "Groq",
            "npm": "@ai-sdk/groq",
            "env": ["GROQ_API_KEY"],
            "models": {
                "llama": {"id": "llama", "name": "Llama", "cost": {"input": 0, "output": 0}},
            },
        },
        "google": {
            "id": "google",
            "name": "Google",
            "npm": "@ai-sdk/google",
            "env": ["GEMINI_API_KEY"],
            "models": {"gemini": {"id": "gemini", "name": "Gemini"}},
        },
        "templated": {
            "id": "templated",
            "name": "Templated",
            "npm": "@ai-sdk/openai-compatible",
            "api": "https://${REGION}.example.com/v1",
            "env": ["TEMPLATED_KEY"],
            "models": {"m": {"id": "m", "name": "M"}},
        },
        "vercel": {
            "id": "vercel",
            "name": "Vercel AI Gateway",
            "npm": "@ai-sdk/gateway",
            "env": ["AI_GATEWAY_API_KEY"],
            "models": {"m": {"id": "m", "name": "M"}},
        },
    }


def test_catalog_providers_cover_openai_compatible_and_routed_providers() -> None:
    catalog = _models_dev_catalog()
    specs = {s["id"]: s for s in catalog_providers(catalog)}
    assert {"anthropic", "deepseek", "groq", "vercel"} <= set(specs)
    # Unsupported SDK (Google generateContent) and templated base URLs are skipped.
    assert "google" not in specs
    assert "templated" not in specs

    anthropic = specs["anthropic"]
    assert anthropic["protocol"] == "messages"
    assert anthropic["endpoint_path"] == "/messages"
    assert anthropic["auth_type"] == "header"
    assert anthropic["auth_header_name"] == "x-api-key"
    assert anthropic["headers_template"]["anthropic-version"] == "2023-06-01"
    assert anthropic["env"] == ["ANTHROPIC_API_KEY"]

    deepseek = specs["deepseek"]
    assert deepseek["protocol"] == "chat-completions"
    assert deepseek["base_url"] == "https://api.deepseek.com"
    assert deepseek["auth_type"] == "bearer"

    # Providers without a models.dev api base use the adapted OpenCode routes.
    assert specs["groq"]["base_url"] == "https://api.groq.com/openai/v1"
    assert specs["vercel"]["base_url"] == "https://ai-gateway.vercel.sh/v1"
    assert specs["vercel"]["protocol"] == "chat-completions"

    assert is_syncable("groq")
    assert is_syncable("anthropic")
    assert not is_syncable("google")


def test_search_catalog_providers_matches_id_and_label_terms() -> None:
    specs = catalog_providers(_models_dev_catalog())
    assert [s["id"] for s in search_catalog_providers(specs, "")] == [s["id"] for s in specs]
    assert [s["id"] for s in search_catalog_providers(specs, "deep")] == ["deepseek"]
    assert [s["id"] for s in search_catalog_providers(specs, "vercel gateway")] == ["vercel"]
    assert search_catalog_providers(specs, "no-such-provider") == []


def test_search_catalog_providers_ranks_prefix_before_substring() -> None:
    specs = [
        {"id": "liquid", "label": "Architect Inference (liquid)"},
        {"id": "groq", "label": "Groq"},
        {"id": "qiniu-ai", "label": "Qiniu"},
        {"id": "qihang-ai", "label": "QiHang"},
        {"id": "subq", "label": "SubQ"},
        {"id": "vercel", "label": "Vercel AI Gateway"},
        {"id": "requesty", "label": "Requesty"},
    ]
    # Name-start matches come first, then word-start, then substring matches.
    assert [s["id"] for s in search_catalog_providers(specs, "q")] == [
        "qiniu-ai", "qihang-ai", "liquid", "groq", "subq", "requesty",
    ]
    assert [s["id"] for s in search_catalog_providers(specs, "gr")] == ["groq"]
    assert [s["id"] for s in search_catalog_providers(specs, "oq")] == ["groq"]
    assert search_catalog_providers(specs, "qy") == []
    # Word-start matches work for longer terms.
    assert [s["id"] for s in search_catalog_providers(specs, "gateway")] == ["vercel"]
    assert [s["id"] for s in search_catalog_providers(specs, "inference")] == ["liquid"]
    assert [s["id"] for s in search_catalog_providers(specs, "ai")] == ["qiniu-ai", "qihang-ai", "vercel"]


def test_rank_catalog_providers_keeps_non_matches_after_matches() -> None:
    specs = [
        {"id": "liquid", "label": "Architect Inference (liquid)"},
        {"id": "groq", "label": "Groq"},
        {"id": "qiniu-ai", "label": "Qiniu"},
        {"id": "qihang-ai", "label": "QiHang"},
        {"id": "subq", "label": "SubQ"},
        {"id": "deepseek", "label": "DeepSeek"},
    ]
    matches, others = rank_catalog_providers(specs, "q")
    # Prefix matches first, then substring matches; non-matches stay after.
    assert [s["id"] for s in matches] == ["qiniu-ai", "qihang-ai", "liquid", "groq", "subq"]
    assert [s["id"] for s in others] == ["deepseek"]
    assert [s["id"] for s in matches + others] == [
        "qiniu-ai", "qihang-ai", "liquid", "groq", "subq", "deepseek",
    ]


def test_parse_models_dev_catalog_models_pricing_and_routes() -> None:
    catalog = _models_dev_catalog()
    parsed = parse_models_dev_catalog(catalog, "deepseek")
    assert set(parsed["models"]) == {"deepseek-v4.1-flash", "deepseek-messages"}
    assert parsed["model_pricing"]["deepseek-v4.1-flash"]["input"] == 0.15
    assert parsed["model_pricing"]["deepseek-v4.1-flash"]["output"] == 0.6
    # Default protocol/base needs no per-model route.
    assert "deepseek-v4.1-flash" not in parsed["model_routes"]
    assert parsed["model_routes"]["deepseek-messages"] == {
        "protocol": "messages",
        "base_url": "https://api.deepseek.com/anthropic/v1",
        "endpoint_path": "/messages",
    }

    anthropic = parse_models_dev_catalog(catalog, "anthropic")
    assert set(anthropic["models"]) == {"claude-sonnet-4-6"}
    assert anthropic["model_pricing"]["claude-sonnet-4-6"]["cache_read"] == 0.3
    assert anthropic["model_pricing"]["claude-sonnet-4-6"]["context"] == 1000000
    assert anthropic["model_routes"] == {}


def test_provider_record_from_catalog_sets_endpoint_and_auth() -> None:
    catalog = _models_dev_catalog()
    deepseek = provider_record_from_catalog("deepseek", catalog, api_key="ds-key")
    assert deepseek.name == "deepseek"
    assert deepseek.api_key == "ds-key"
    assert deepseek.base_url == "https://api.deepseek.com"
    assert deepseek.endpoint_path == "/chat/completions"
    assert deepseek.auth_type == "bearer"
    assert set(deepseek.models) == {"deepseek-v4.1-flash", "deepseek-messages"}
    assert deepseek.model_pricing["deepseek-v4.1-flash"]["input"] == 0.15

    anthropic = provider_record_from_catalog("anthropic", catalog)
    assert anthropic.base_url == "https://api.anthropic.com/v1"
    assert anthropic.endpoint_path == "/messages"
    assert anthropic.auth_type == "header"
    assert anthropic.auth_header_name == "x-api-key"
    assert anthropic.headers_template["anthropic-version"] == "2023-06-01"
    assert anthropic.model_routes == {}
    assert set(anthropic.models) == {"claude-sonnet-4-6"}


def test_sync_provider_models_uses_catalog_for_non_preset_providers() -> None:
    catalog = _models_dev_catalog()
    record = ProviderRecord(
        name="deepseek",
        base_url="https://api.deepseek.com",
        endpoint_path="/chat/completions",
        active_models={"deepseek-v4.1-flash": True, "removed-model": True},
    )
    calls = []

    def fake_fetch(url, headers, timeout):
        calls.append(url)
        assert url == MODELS_DEV_URL
        return catalog

    summary = sync_provider_models(record, fetch_json=fake_fetch)
    assert calls == [MODELS_DEV_URL]
    assert summary["source"] == "models.dev"
    assert summary["models"] == 2
    assert summary["priced"] == 2
    assert set(record.models) == {"deepseek-v4.1-flash", "deepseek-messages"}
    assert record.model_pricing["deepseek-messages"]["output"] == 2.0
    assert record.model_routes["deepseek-messages"]["protocol"] == "messages"
    # Active flags survive only for models that still exist in the catalog.
    assert record.active_models == {"deepseek-v4.1-flash": True}

    unknown = ProviderRecord(name="not-in-catalog", base_url="https://example.com/v1")
    try:
        sync_provider_models(unknown, fetch_json=lambda url, headers, timeout: catalog)
    except ValueError as exc:
        assert "not-in-catalog" in str(exc)
    else:
        raise AssertionError("expected ValueError for a provider missing from models.dev")

def test_opencode_go_preset_adds_session_header_idempotently() -> None:
    assert PRESETS["opencode-go"]["session_header"] == "x-opencode-session"
    record = ProviderRecord(name="opencode-go", api_key="go-key")
    apply_preset(record)
    first = record.headers_template.get("x-opencode-session", "")
    assert first.startswith("ses_")
    assert ensure_session_headers(record) is False
    assert record.headers_template["x-opencode-session"] == first
    # Existing records without the header get one lazily.
    legacy = ProviderRecord(
        name="opencode-go",
        base_url="https://opencode.ai/inference/go/openai/v1",
        headers_template={},
    )
    assert ensure_session_headers(legacy) is True
    assert legacy.headers_template["x-opencode-session"].startswith("ses_")
    # A renamed record pointing at the Go endpoint also gets one.
    aliased = ProviderRecord(name="my-go", base_url="https://opencode.ai/inference/go/openai/v1")
    assert ensure_session_headers(aliased) is True
    # Unrelated providers are untouched.
    other = ProviderRecord(name="deepseek", base_url="https://api.deepseek.com", headers_template={})
    assert ensure_session_headers(other) is False
    assert other.headers_template == {}


def test_responses_request_clamps_min_and_caps_to_model_output_limit(tmp_path) -> None:
    record = ProviderRecord(
        name="opencode-go",
        api_key="k",
        base_url="https://opencode.ai/inference/go/openai/v1",
        endpoint_path="/chat/completions",
        auth_type="bearer",
        body_template='{"model": "${model}", "messages": ${messages_json}, "temperature": ${temperature}, "max_tokens": ${max_tokens}}',
        model_pricing={"muse-ember-1.1": {"input": 0.07, "output": 0.35, "max_output": 32}},
        model_routes={
            "muse-ember-1.1": {
                "protocol": "responses",
                "base_url": "https://opencode.ai/inference/go/openai/v1",
                "endpoint_path": "/responses",
            },
        },
    )
    bodies = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={
            "output": [{"content": [{"type": "output_text", "text": "ok"}]}],
            "usage": {"input_tokens": 5, "output_tokens": 16},
        })

    provider = HttpProvider(record, log_service=_local_log(tmp_path))
    provider._build_client = lambda: httpx.Client(
        base_url=record.base_url, transport=httpx.MockTransport(handler)
    )
    # A 1-token probe must still meet the Responses minimum of 16.
    _, usage = provider.chat([Message(role="user", content="hi")], model="muse-ember-1.1", max_tokens=1)
    assert bodies[-1]["max_output_tokens"] == 16
    assert bodies[-1]["store"] is False
    assert usage.output_tokens == 16
    # Large requests are capped by the synced model output limit.
    provider.chat([Message(role="user", content="hi")], model="muse-ember-1.1", max_tokens=1000)
    assert bodies[-1]["max_output_tokens"] == 32


def test_provider_http_error_includes_sanitized_response_body(tmp_path) -> None:
    record = ProviderRecord(
        name="opencode-go",
        api_key="super-secret-key",
        base_url="https://opencode.ai/inference/go/openai/v1",
        endpoint_path="/chat/completions",
        auth_type="bearer",
        body_template='{"model": "${model}", "messages": ${messages_json}, "temperature": ${temperature}, "max_tokens": ${max_tokens}}',
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={
            "type": "error",
            "error": {
                "type": "MissingSessionID",
                "message": "Request is missing x-opencode-session (key super-secret-key)",
            },
        })

    provider = HttpProvider(record, log_service=_local_log(tmp_path))
    provider._build_client = lambda: httpx.Client(
        base_url=record.base_url, transport=httpx.MockTransport(handler)
    )
    try:
        provider.chat([Message(role="user", content="hi")], model="m")
    except httpx.HTTPStatusError as exc:
        text = str(exc)
        assert "MissingSessionID" in text
        assert "super-secret-key" not in text
    else:
        raise AssertionError("expected HTTPStatusError")

def test_sync_existing_mode_keeps_curated_selection_and_custom_models() -> None:
    catalog = _models_dev_catalog()
    record = ProviderRecord(
        name="deepseek",
        base_url="https://api.deepseek.com",
        models={"deepseek-v4.1-flash": "deepseek-v4.1-flash", "my-custom": "my-custom"},
        model_pricing={
            "deepseek-v4.1-flash": {"input": 99.0, "output": 99.0},
            "my-custom": {"input": 9.0, "output": 9.0},
        },
        model_routes={"my-custom": {"protocol": "responses", "endpoint_path": "/responses"}},
    )
    summary = sync_provider_models(
        record, fetch_json=lambda url, headers, timeout: catalog, mode="existing"
    )
    assert summary["models"] == 2
    # Curated selection kept: removed catalog models do not come back.
    assert set(record.models) == {"deepseek-v4.1-flash", "my-custom"}
    # Pricing/routes refreshed for the kept catalog model, custom untouched.
    assert record.model_pricing["deepseek-v4.1-flash"]["input"] == 0.15
    assert record.model_pricing["my-custom"]["input"] == 9.0
    assert record.model_routes["my-custom"]["protocol"] == "responses"

    # Previewing the catalog for selective restore does not mutate the record.
    parsed, _ = fetch_provider_catalog(
        record, fetch_json=lambda url, headers, timeout: catalog
    )
    assert "deepseek-messages" in parsed["models"]
    assert "deepseek-messages" not in record.models


def test_sync_existing_mode_live_preset_keeps_selection() -> None:
    record = ProviderRecord(
        name="opencode-go",
        api_key="go-key",
        models={"deepseek-v4.1-flash": "deepseek-v4.1-flash", "my-custom": "my-custom"},
    )

    def fake_fetch(url, headers, timeout):
        assert url == PRESETS["opencode-go"]["catalog_url"]
        return _opencode_catalog()

    summary = sync_provider_models(record, fetch_json=fake_fetch, mode="existing")
    assert summary["models"] == 2
    assert set(record.models) == {"deepseek-v4.1-flash", "my-custom"}
    assert "gpt-5.2" not in record.models
    assert record.model_pricing["deepseek-v4.1-flash"]["input"] == 0.12
    assert record.headers_template.get("x-opencode-session", "").startswith("ses_")

    # Full sync (default) still restores every catalog model.
    summary_full = sync_provider_models(record, fetch_json=fake_fetch)
    assert summary_full["models"] == 3
    assert set(record.models) == {"deepseek-v4.1-flash", "gpt-5.2", "claude-sonnet-4-6"}
