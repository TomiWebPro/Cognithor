"""Non-numeric provider usage values cannot kill the turn (#581).

`HttpProvider.chat` applied bare ``int()``/``float()`` to the provider's
usage leaves. A truthy non-numeric value at a configured usage path
(``"N/A"``, ``"1.5"``, a list, an object, ``NaN``) raised ``ValueError`` /
``TypeError`` out of accounting, killing an otherwise-successful agent turn
— and a ``"nan"``/``"inf"`` cost silently became a non-finite ``info.cost``
that poisoned ``run_loop`` totals. Usage leaves are coerced to sane values
(``0``/``0.0``) so content is always returned and the turn completes.

Observation smokes: structural facts only (returned content, coerced token
and cost values, finiteness), never provider internals. Mocked httpx
transport, no network. Streaming usage chunks are covered too.
"""

from __future__ import annotations

import json
import logging
import math

import httpx
import pytest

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


def _record(**overrides) -> ProviderRecord:
    base = dict(
        name="mock",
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


@pytest.mark.parametrize("bad", ["N/A", [1], {"x": 1}, True, "nan", "inf", None])
def test_non_numeric_usage_values_coerced_not_raised(tmp_path, monkeypatch, bad) -> None:
    """Parity (#581): the turn completes and usage is sane for any leaf type."""
    provider = HttpProvider(_record(), log_service=_log(tmp_path))

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "hello from mock"}}],
                "usage": {"prompt_tokens": bad, "completion_tokens": bad, "cost": bad},
            },
        )

    _patch_transport(monkeypatch, provider, handler)
    content, usage = provider.chat(
        [Message(role="user", content="hi")], model="m1")

    assert content == "hello from mock"
    assert isinstance(usage.input_tokens, int)
    assert isinstance(usage.output_tokens, int)
    assert usage.input_tokens == 0
    assert usage.output_tokens == 0
    assert isinstance(usage.cost, float)
    assert usage.cost == 0.0
    assert math.isfinite(usage.cost)
    provider.close()


@pytest.mark.parametrize("bad,expected", [(1.9, 1), ("12", 12), ("12.0", 12), ("1.5", 1)])
def test_numeric_like_usage_values_stay_sane(tmp_path, monkeypatch, bad, expected) -> None:
    """Parity (#581): numeric and numeric-string leaves coerce without raising."""
    provider = HttpProvider(_record(), log_service=_log(tmp_path))

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "ok"}}],
                "usage": {"prompt_tokens": bad, "completion_tokens": bad, "cost": bad},
            },
        )

    _patch_transport(monkeypatch, provider, handler)
    content, usage = provider.chat(
        [Message(role="user", content="hi")], model="m1")

    assert content == "ok"
    assert usage.input_tokens == expected
    assert usage.output_tokens == expected
    assert usage.cost == pytest.approx(float(bad))
    assert math.isfinite(usage.cost)
    provider.close()


def test_streaming_non_numeric_usage_coerced(tmp_path, monkeypatch) -> None:
    """Parity (#581): streamed usage chunks take the same coercion path."""
    record = _record(is_streaming=True,
                     response_content_path="choices.0.delta.content")
    provider = HttpProvider(record, log_service=_log(tmp_path))

    def handler(request: httpx.Request) -> httpx.Response:
        lines = [
            json.dumps({"choices": [{"delta": {"content": "hel"}}]}),
            json.dumps({"usage": {"prompt_tokens": "N/A", "completion_tokens": [2],
                                  "cost": "nan"}}),
            json.dumps({"choices": [{"delta": {"content": "lo"}}]}),
        ]
        return httpx.Response(200, content="\n".join(lines).encode("utf-8"))

    _patch_transport(monkeypatch, provider, handler)
    content, usage = provider.chat(
        [Message(role="user", content="hi")], model="m1")

    assert content == "hello"
    assert usage.input_tokens == 0
    assert usage.output_tokens == 0
    assert usage.cost == 0.0
    assert math.isfinite(usage.cost)
    provider.close()
