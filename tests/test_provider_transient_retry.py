"""Transient HTTP retry tests for ``endpoint.providers.HttpProvider``.

``ProviderRecord.max_retries`` (default 3) was stored in the DB and documented
as the maximum number of retry attempts for failed requests, but
``HttpProvider.chat`` never retried transient 429/502/503/504 responses.
"""
from __future__ import annotations

import httpx
import pytest

from endpoint.models import Message, ProviderRecord
from endpoint.providers import HttpProvider
from log_service import LogService
from log_service.database import LogDatabase


def _make_provider(tmp_path, monkeypatch, handler, max_retries: int = 3) -> HttpProvider:
    rec = ProviderRecord(
        name="mock",
        api_key="secret-key",
        base_url="https://llm.example.test",
        endpoint_path="/v1/chat/completions",
        auth_type="bearer",
        max_retries=max_retries,
        timeout_seconds=30,
        body_template='{"model": "${model}", "messages": ${messages_json}}',
        response_content_path="choices.0.message.content",
        response_usage_input_path="usage.prompt_tokens",
        response_usage_output_path="usage.completion_tokens",
    )
    provider = HttpProvider(rec, log_service=LogService(database=LogDatabase(db_path=tmp_path / "logs.db")))
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        provider,
        "_build_client",
        lambda: httpx.Client(base_url=rec.base_url, transport=transport),
    )
    return provider


def test_retries_transient_503_up_to_max_retries_and_succeeds(tmp_path, monkeypatch) -> None:
    calls = 0
    sleeps: list[float] = []
    monkeypatch.setattr("endpoint.providers.time.sleep", lambda s: sleeps.append(s))

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls <= 2:
            return httpx.Response(503, text="upstream busy")
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "ok after retry"}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 3},
            },
        )

    provider = _make_provider(tmp_path, monkeypatch, handler, max_retries=3)
    content, usage = provider.chat([Message(role="user", content="hi")], model="m1")
    assert content == "ok after retry"
    assert calls == 3
    assert sleeps == [1.0, 2.0]
    assert usage.input_tokens == 5
    assert usage.output_tokens == 3


def test_respects_retry_after_header_and_exhausts_max_retries(tmp_path, monkeypatch) -> None:
    calls = 0
    sleeps: list[float] = []
    monkeypatch.setattr("endpoint.providers.time.sleep", lambda s: sleeps.append(s))

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(503, headers={"Retry-After": "0.5"}, text="still down")

    provider = _make_provider(tmp_path, monkeypatch, handler, max_retries=2)
    with pytest.raises(httpx.HTTPStatusError):
        provider.chat([Message(role="user", content="hi")], model="m1")
    assert calls == 3  # 1 initial + 2 retries
    assert sleeps == [0.5, 0.5]


def test_does_not_retry_non_transient_500_or_410(tmp_path, monkeypatch) -> None:
    for status in (400, 410, 500):
        calls = 0

        def handler(_request: httpx.Request, s=status) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(s, text="permanent error")

        provider = _make_provider(tmp_path / f"s{status}", monkeypatch, handler, max_retries=3)
        with pytest.raises(httpx.HTTPStatusError):
            provider.chat([Message(role="user", content="hi")], model="m1")
        assert calls == 1


def test_streamed_deltas_survive_a_retry_and_keep_cache_usage(tmp_path, monkeypatch) -> None:
    """Live streaming, transient retry and cache accounting share one request loop."""
    calls = 0
    monkeypatch.setattr("endpoint.providers.time.sleep", lambda _s: None)

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert b'"stream"' in request.content
        if calls == 1:
            return httpx.Response(503, text="upstream busy")
        return httpx.Response(200, text=(
            'data: {"choices":[{"delta":{"reasoning_content":"think"}}]}\n\n'
            'data: {"choices":[{"delta":{"content":"hel"}}]}\n\n'
            'data: {"choices":[{"delta":{"content":"lo"}}]}\n\n'
            'data: {"choices":[],"usage":{"prompt_tokens":9,"completion_tokens":4,'
            '"prompt_tokens_details":{"cached_tokens":6}}}\n\n'
            "data: [DONE]\n\n"
        ))

    deltas: list[tuple[str, str]] = []
    provider = _make_provider(tmp_path, monkeypatch, handler)
    content, usage = provider.chat(
        [Message(role="user", content="hi")], model="m1",
        on_delta=lambda kind, text: deltas.append((kind, text)),
    )

    assert calls == 2
    assert content == "hello"
    assert deltas == [("reasoning", "think"), ("content", "hel"), ("content", "lo")]
    assert usage.reasoning_content == "think"
    assert (usage.input_tokens, usage.output_tokens, usage.cache_read_tokens) == (9, 4, 6)


@pytest.mark.parametrize(
    ("protocol", "reply", "usage_fields", "expected"),
    [
        (
            "messages",
            {"content": [{"type": "text", "text": "routed"}]},
            {"input_tokens": 9, "output_tokens": 4,
             "cache_read_input_tokens": 6, "cache_creation_input_tokens": 2},
            (17, 4, 6, 2),
        ),
        (
            "responses",
            {"output": [{"content": [{"type": "output_text", "text": "routed"}]}]},
            {"input_tokens": 9, "output_tokens": 4, "input_tokens_details": {"cached_tokens": 6}},
            (9, 4, 6, 0),
        ),
    ],
)
def test_routed_protocols_are_retried_and_keep_cache_usage(
    tmp_path, monkeypatch, protocol, reply, usage_fields, expected,
) -> None:
    """Per-model protocol routes use the same retry loop and cache accounting as chat."""
    urls: list[str] = []
    monkeypatch.setattr("endpoint.providers.time.sleep", lambda _s: None)

    def handler(request: httpx.Request) -> httpx.Response:
        urls.append(str(request.url))
        if len(urls) == 1:
            return httpx.Response(503, text="upstream busy")
        return httpx.Response(200, json={**reply, "usage": usage_fields})

    provider = _make_provider(tmp_path, monkeypatch, handler)
    # Usage of a routed model lives where its protocol says, not where the
    # provider's own chat paths point.
    provider.record.response_usage_input_path = "meta.prompt_tokens"
    provider.record.model_routes = {
        "m1": {"protocol": protocol, "endpoint_path": f"/v1/{protocol}"},
    }
    content, usage = provider.chat([Message(role="user", content="hi")], model="m1")

    assert urls == [f"https://llm.example.test/v1/{protocol}"] * 2
    assert content == "routed"
    assert (
        usage.input_tokens, usage.output_tokens,
        usage.cache_read_tokens, usage.cache_write_tokens,
    ) == expected


def test_error_body_is_surfaced_once_retries_are_exhausted(tmp_path, monkeypatch) -> None:
    calls = 0
    monkeypatch.setattr("endpoint.providers.time.sleep", lambda _s: None)

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(503, text="pool drained for secret-key")

    provider = _make_provider(tmp_path, monkeypatch, handler, max_retries=1)
    with pytest.raises(httpx.HTTPStatusError) as caught:
        provider.chat([Message(role="user", content="hi")], model="m1")

    assert calls == 2
    assert "pool drained for" in str(caught.value)
    assert "secret-key" not in str(caught.value)
