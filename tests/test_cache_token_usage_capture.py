"""Prompt-cache usage is captured instead of dropped (research 2026-12-18).

E10 found the Cognithor usage object recorded only input/output tokens, so
cache-inclusive prompt cost could not be compared with OpenCode's
cache-inclusive figure. ``HttpProvider.chat`` now reads the common provider
cache dialects into ``UsageInfo.cache_read_tokens`` / ``cache_write_tokens``
and the runner carries the split through the per-turn usage and the
``run_loop`` summary.

Offline only: a mocked httpx transport for the provider, a scripted endpoint
for the runner. No network, no model.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import httpx
import pytest

from app_check import make_services, stop_services
from core.agent.runner import AgentRunner
from endpoint.models import Message, ProviderRecord
from endpoint.providers import HttpProvider, UsageInfo
from log_service import DbLogHandler, LogService
from log_service.database import LogDatabase

BODY_TEMPLATE = (
    '{"model": "${model}", "messages": ${messages_json}, '
    '"temperature": ${temperature}, "max_tokens": ${max_tokens}}'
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


def _chat_with_usage(tmp_path, monkeypatch, usage: dict):
    provider = HttpProvider(_record(), log_service=_log(tmp_path))

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "ok"}}],
                "usage": usage,
            },
        )

    _patch_transport(monkeypatch, provider, handler)
    content, info = provider.chat([Message(role="user", content="hi")], model="m1")
    provider.close()
    assert content == "ok"
    return info


def test_openai_cached_tokens_captured(tmp_path, monkeypatch) -> None:
    info = _chat_with_usage(tmp_path, monkeypatch, {
        "prompt_tokens": 1000,
        "completion_tokens": 20,
        "prompt_tokens_details": {"cached_tokens": 800},
    })
    assert info.input_tokens == 1000
    assert info.cache_read_tokens == 800
    assert info.cache_write_tokens == 0


def test_anthropic_cache_read_and_creation_captured(tmp_path, monkeypatch) -> None:
    info = _chat_with_usage(tmp_path, monkeypatch, {
        "prompt_tokens": 900,
        "completion_tokens": 10,
        "cache_read_input_tokens": 600,
        "cache_creation_input_tokens": 200,
    })
    assert info.cache_read_tokens == 600
    assert info.cache_write_tokens == 200


def test_deepseek_cache_hit_captured(tmp_path, monkeypatch) -> None:
    info = _chat_with_usage(tmp_path, monkeypatch, {
        "prompt_tokens": 500,
        "completion_tokens": 5,
        "prompt_cache_hit_tokens": 300,
    })
    assert info.cache_read_tokens == 300


def test_absent_cache_fields_stay_zero(tmp_path, monkeypatch) -> None:
    info = _chat_with_usage(tmp_path, monkeypatch, {
        "prompt_tokens": 10, "completion_tokens": 2,
    })
    assert info.cache_read_tokens == 0
    assert info.cache_write_tokens == 0


def test_non_numeric_cache_fields_coerced(tmp_path, monkeypatch) -> None:
    info = _chat_with_usage(tmp_path, monkeypatch, {
        "prompt_tokens": 10,
        "completion_tokens": 2,
        "prompt_tokens_details": {"cached_tokens": "N/A"},
        "cache_creation_input_tokens": [1],
    })
    assert info.cache_read_tokens == 0
    assert info.cache_write_tokens == 0


def test_streaming_cache_fields_captured(tmp_path, monkeypatch) -> None:
    record = _record(is_streaming=True,
                     response_content_path="choices.0.delta.content")
    provider = HttpProvider(record, log_service=_log(tmp_path))

    def handler(request: httpx.Request) -> httpx.Response:
        lines = [
            json.dumps({"choices": [{"delta": {"content": "hel"}}]}),
            json.dumps({"usage": {"prompt_tokens": 40, "completion_tokens": 1,
                                  "prompt_tokens_details": {"cached_tokens": 30}}}),
            json.dumps({"choices": [{"delta": {"content": "lo"}}]}),
        ]
        return httpx.Response(200, content="\n".join(lines).encode("utf-8"))

    _patch_transport(monkeypatch, provider, handler)
    content, info = provider.chat([Message(role="user", content="hi")], model="m1")
    provider.close()
    assert content == "hello"
    assert info.input_tokens == 40
    assert info.cache_read_tokens == 30
    assert info.cache_write_tokens == 0


class _ScriptedEndpoint:
    """Fake provider gateway: one scripted reply per ``chat()`` call."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.tracker = self

    def chat(self, messages, **kwargs):
        text, cache_read, cache_write = self.replies.pop(0)
        return text, UsageInfo(
            input_tokens=10, output_tokens=5, cost=0.001, model="fake-model",
            cache_read_tokens=cache_read, cache_write_tokens=cache_write)

    def record_run(self, **kwargs):
        pass


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


def test_runner_carries_cache_tokens_per_turn_and_summary() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            endpoint = _ScriptedEndpoint([
                (json.dumps({"command": "create_note",
                             "title": "n", "content": "x"}), 100, 10),
                ("done", 50, 5),
            ])
            runner = AgentRunner(
                app_tab_mgr=services["app_tab_mgr"],
                endpoint_mgr=endpoint,
                agent_mgr=services["agent_mgr"],
                past_actions_svc=services["past_actions_svc"],
                notes_manager=services["notes_manager"],
                diary_svc=services["diary_svc"],
                alarm_svc=services["alarm_svc"],
                agent_app_mgr=services["agent_app_mgr"],
                time_svc=services["time_svc"],
            )
            result = runner.run_loop(aid, max_turns=4)

            assert result["status"] == "completed"
            assert result["turns"][0]["usage"]["cache_read_tokens"] == 100
            assert result["turns"][0]["usage"]["cache_write_tokens"] == 10
            assert result["turns"][1]["usage"]["cache_read_tokens"] == 50
            assert result["usage"]["cache_read_tokens"] == 150
            assert result["usage"]["cache_write_tokens"] == 15
        finally:
            stop_services(services)
