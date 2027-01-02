"""Claude only reuses a prompt up to a mark, so the stable tabs get one."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import httpx
import pytest

from app_check import install_app, make_services, stop_services
from core.app.context_render import cache_cuts
from endpoint.models import Message, ProviderRecord
from endpoint.providers import DEFAULT_BODY_TEMPLATE, MESSAGES_BODY_TEMPLATE, HttpProvider
from log_service import LogService
from log_service.database import LogDatabase

PROMPT = (
    "Be brief.\n\nAgent Nova\n\n[tab 1] [Apps]\n  git\n\n[tab 2] [File]\n  text\n\n"
    "[tab 3] [Past Actions]\n  none\n\n[tab 4] [Time]\n  noon"
)
MARK = {"type": "ephemeral"}


def _provider(tmp_path, **fields) -> HttpProvider:
    fields = dict(
        name="p", api_key="k", base_url="https://api.anthropic.com",
        endpoint_path="/v1/messages", body_template=MESSAGES_BODY_TEMPLATE,
        response_content_path="content.0.text",
    ) | fields
    log = LogService(database=LogDatabase(db_path=tmp_path / "l.db", use_encryption=False))
    return HttpProvider(ProviderRecord(**fields), log_service=log)


def _ask(provider, monkeypatch, answer, model="claude-opus-5-6"):
    sent = []

    def reply(request):
        sent.append(json.loads(request.content))
        return answer(sent)

    monkeypatch.setattr(provider, "_build_client", lambda: httpx.Client(
        base_url=provider.record.base_url, transport=httpx.MockTransport(reply)))
    message = Message(role="user", content=PROMPT, cache_cuts=cache_cuts(PROMPT))
    return sent, provider.chat([message], model, 0.5, 100)[1]


def _claude(usage=None):
    return lambda sent: httpx.Response(200, json={
        "content": [{"type": "text", "text": "ok"}],
        "usage": usage or {"input_tokens": 5, "output_tokens": 1},
    })


def _chat(sent):
    return httpx.Response(200, json={
        "choices": [{"message": {"content": "ok"}}],
        "usage": {"prompt_tokens": 5, "completion_tokens": 1},
    })


def test_marks_end_before_the_part_that_changes_every_turn(tmp_path, monkeypatch):
    sent, _ = _ask(_provider(tmp_path), monkeypatch, _claude())
    blocks = sent[0]["messages"][0]["content"]
    assert "".join(b["text"] for b in blocks) == PROMPT
    assert [b["text"][:7] for b in blocks] == ["Be brie", "[tab 1]", "[tab 2]", "[tab 3]"]
    assert [b.get("cache_control") for b in blocks] == [None, MARK, MARK, None]


def test_a_prompt_without_a_known_tail_stays_one_text(tmp_path, monkeypatch):
    assert cache_cuts("[tab 1] [Apps]\n[tab 2] [Time]") == ()
    assert cache_cuts("Just a question") == ()
    assert cache_cuts("[tab 1] [Past Actions]") == ()


@pytest.mark.parametrize(("url", "model", "marked"), [
    ("https://openrouter.ai/api/v1", "anthropic/claude-opus-5.6", True),
    ("https://openrouter.ai/api/v1", "openai/gpt-6.2", False),
    ("https://gateway.example.test/v1", "anthropic/claude-opus-5.6", False),
])
def test_only_claude_on_openrouter_is_marked_in_chat_format(
    tmp_path, monkeypatch, url, model, marked
):
    provider = _provider(
        tmp_path, base_url=url, endpoint_path="/chat/completions",
        body_template=DEFAULT_BODY_TEMPLATE,
        response_content_path="choices.0.message.content",
    )
    sent, _ = _ask(provider, monkeypatch, _chat, model)
    assert isinstance(sent[0]["messages"][0]["content"], list) is marked


def test_a_server_that_refuses_marks_gets_plain_text_from_then_on(tmp_path, monkeypatch):
    provider = _provider(tmp_path)

    def answer(sent):
        if isinstance(sent[-1]["messages"][0]["content"], list):
            return httpx.Response(400, json={"error": "cache_control: unknown field"})
        return _claude()(sent)

    sent, _ = _ask(provider, monkeypatch, answer)
    assert [type(s["messages"][0]["content"]) for s in sent] == [list, str]
    assert sent[1]["messages"][0]["content"] == PROMPT
    provider.chat([Message("user", PROMPT, cache_cuts(PROMPT))], "claude-opus-5-6", 0.5, 100)
    assert len(sent) == 3 and sent[2]["messages"][0]["content"] == PROMPT


def test_reused_tokens_count_as_input_at_their_own_price(tmp_path, monkeypatch):
    usage = {
        "input_tokens": 1000, "output_tokens": 100,
        "cache_read_input_tokens": 8000, "cache_creation_input_tokens": 1000,
    }
    prices = {"input": 4.0, "output": 20.0, "cache_read": 0.2, "cache_write": 5.0}
    _, info = _ask(
        _provider(tmp_path, model_pricing={"claude-opus-5-6": prices}),
        monkeypatch, _claude(usage),
    )
    assert info.input_tokens == 10_000
    assert info.cost == pytest.approx((1000 * 4 + 8000 * 0.2 + 1000 * 5 + 100 * 20) / 1e6)
    _, info = _ask(
        _provider(tmp_path, model_pricing={"claude-opus-5-6": {"input": 4.0, "output": 20.0}}),
        monkeypatch, _claude(usage),
    )
    assert info.cost == pytest.approx((10_000 * 4 + 100 * 20) / 1e6)


def test_the_marked_part_is_the_same_on_the_next_turn():
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            tabs, notes = services["app_tab_mgr"], services["notes_manager"]
            install_app(services, agent_id, "read_from_file")
            notes.create_note(agent_id, "remember", "milk", 5)

            def stable():
                tabs.advance_turn(agent_id, notes_manager=notes)
                text = tabs.get_agent_context(
                    agent_id, max_past_actions=5, context_window=100_000, notes_manager=notes)
                cuts = cache_cuts(text)
                assert text[cuts[-1]:].split("] ", 1)[1].startswith("[Past Actions]")
                return text[:cuts[-1]]

            first = stable()
            services["past_actions_svc"].record_action(agent_id, "assistant", "did something")
            assert stable() == first
            assert "remember" not in first
        finally:
            stop_services(services)
