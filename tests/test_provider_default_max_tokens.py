"""Targeted test for endpoint.providers.DEFAULT_MAX_TOKENS (16384).

Evidence: Q31 hy4-flash A/B (iter 232 vs 233): raising max_tokens from 4096 to
16384 eliminated 5/6 empty_response truncations (all 6/6 at 4096 hit exact
output_tokens=4096), raised pass rate 3/4 -> 4/4, achieved 2/4 full 7-edge org
closure (vs 0/4), and lowered turns 219 -> 205, input 582k -> 526k, wall
2324s -> 2214s.
"""
from __future__ import annotations

import json

import httpx

from endpoint.models import Message, ProviderRecord
from endpoint.providers import DEFAULT_MAX_TOKENS, HttpProvider


def _make_provider(captured: list[dict]) -> HttpProvider:
    rec = ProviderRecord(
        name="fake-prov",
        base_url="https://example.invalid/v1",
        endpoint_path="/chat/completions",
        auth_type="bearer",
        api_key="test-key",
        models=["m1"],
        body_template=(
            '{"model": "${model}", "messages": ${messages_json}, '
            '"temperature": ${temperature}, "max_tokens": ${max_tokens}}'
        ),
        response_content_path="choices.0.message.content",
    )
    prov = HttpProvider(rec)

    def _handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "ok"}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 2},
            },
        )

    fake_client = httpx.Client(
        base_url=rec.base_url,
        transport=httpx.MockTransport(_handler),
    )
    prov._get_client = lambda: fake_client
    return prov


def test_default_max_tokens_constant_is_16384() -> None:
    assert DEFAULT_MAX_TOKENS == 16384


def test_chat_uses_default_max_tokens_when_omitted() -> None:
    captured: list[dict] = []
    prov = _make_provider(captured)
    content, _usage = prov.chat([Message(role="user", content="hi")], model="m1")
    assert content == "ok"
    assert len(captured) == 1
    assert captured[0]["max_tokens"] == 16384


def test_chat_respects_explicit_max_tokens() -> None:
    captured: list[dict] = []
    prov = _make_provider(captured)
    content, _usage = prov.chat(
        [Message(role="user", content="hi")], model="m1", max_tokens=2048
    )
    assert content == "ok"
    assert len(captured) == 1
    assert captured[0]["max_tokens"] == 2048
