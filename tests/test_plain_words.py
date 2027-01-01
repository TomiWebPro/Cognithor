"""Rewording an agent's thoughts with a light model of its own provider."""

from __future__ import annotations

import json
import types

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agents_service import AgentManager
from api_service.auth import create_access_token
from api_service.database import ApiConfigManager
from api_service.plain_words import (
    MAX_TEXT_CHARS,
    NoLightModel,
    choose_models,
    parse_answer,
    reword,
)
from api_service.routers import agents_router
from endpoint.light_model import is_light, light_models
from endpoint.models import ProviderRecord
from endpoint.providers import UsageInfo


def _provider(*models: str, name: str = "hub", prices: dict | None = None) -> ProviderRecord:
    return ProviderRecord(
        name=name,
        models={m: m for m in models},
        model_pricing={m: {"input": p / 5, "output": p * 4 / 5}
                       for m, p in (prices or {}).items()},
    )


class _Endpoint:
    """Scripted gateway: answers by model, records every call."""

    def __init__(self, *providers: ProviderRecord, answers: dict | None = None):
        self._providers = {p.name: p for p in providers}
        self.tracker = self
        self.answers = answers or {}
        self.calls: list[dict] = []

    def get_provider(self, name):
        return self._providers.get(name)

    def get_active_provider(self):
        return next(iter(self._providers.values()), None)

    def chat(self, messages, **kwargs):
        self.calls.append({"text": messages[0].content, **kwargs})
        answer = self.answers.get(kwargs["model"], '[{"line": "ok", "steps": []}]')
        if isinstance(answer, Exception):
            raise answer
        return answer, UsageInfo(
            input_tokens=5, output_tokens=3, cost=0.0, model=kwargs["model"])


def _agent(model_ref: str | None):
    return types.SimpleNamespace(agent_id="abc123", model_ref=model_ref)


@pytest.mark.parametrize("name", [
    "claude-haiku-5-5", "openai/gpt-5.4-mini", "google/gemini-3-flash-lite",
    "z-ai/glm-4.5-air", "moonshotai/kimi-k3.2-flash", "mistral-small-4",
    "nobody/some-model-8b-instruct",
])
def test_light_names(name: str) -> None:
    assert is_light(name)


@pytest.mark.parametrize("name", [
    "claude-opus-5-6", "google/gemini-3-pro", "minimax/minimax-m3",
    "nobody/some-model-70b", "nobody/some-model-1b", "openai/gpt-6-astra",
    # A big model stays big, even when its name has a light word in it.
    "nobody/flash-moe-400b",
])
def test_names_that_are_not_light(name: str) -> None:
    assert not is_light(name)


def test_the_agents_own_maker_comes_first_then_the_price() -> None:
    hub = _provider(
        "anthropic/claude-opus-5-6", "anthropic/claude-haiku-5-5",
        "deepseek/deepseek-v4.1-flash", "unknown/tiny-thing-lite",
        prices={"anthropic/claude-haiku-5-5": 0.6,
                "deepseek/deepseek-v4.1-flash": 0.3,
                "unknown/tiny-thing-lite": 0.1},
    )
    assert light_models(hub, "anthropic/claude-opus-5-6") == [
        "anthropic/claude-haiku-5-5", "unknown/tiny-thing-lite",
        "deepseek/deepseek-v4.1-flash",
    ]


def test_models_for_other_jobs_and_free_variants_are_left_out() -> None:
    hub = _provider(
        "google/gemini-3-flash-image", "openai/gpt-5.4-mini-tts",
        "acme/mini-embedding", "acme/flash:free", "acme/flash",
    )
    assert light_models(hub) == ["acme/flash"]


def test_without_a_telling_name_the_price_decides() -> None:
    hub = _provider("big", "cheap", "middle", "unpriced",
                    prices={"big": 30.0, "cheap": 1.0, "middle": 20.0})
    assert light_models(hub, "big") == ["cheap"]
    assert light_models(_provider("big", "other"), "big") == []


def test_only_the_agents_own_provider_is_used_unless_one_is_named() -> None:
    gateway = _Endpoint(
        _provider("claude-opus-5-6", name="mine"),
        _provider("gemini-3-flash", name="elsewhere"),
    )
    agent = _agent("mine::claude-opus-5-6")
    with pytest.raises(NoLightModel):
        choose_models(gateway, agent)
    assert choose_models(gateway, agent, "elsewhere::gemini-3-flash") == [
        ("elsewhere", "gemini-3-flash")]
    for wrong in ("elsewhere::invented", "nowhere::x", "::x", "x"):
        with pytest.raises(ValueError):
            choose_models(gateway, agent, wrong)


def test_answers_are_read_strictly() -> None:
    wrapped = 'Here:\n```json\n[{"line": " a \\n b ", "steps": ["x", "", "y", 3]}]\n```'
    assert parse_answer(wrapped, 1) == [{"line": "a b", "steps": ["x", "y"]}]
    assert parse_answer('["one", "two"]', 2) == [
        {"line": "one", "steps": []}, {"line": "two", "steps": []}]
    # One step alone is not a sequence.
    assert parse_answer('[{"line": "a", "steps": ["x"]}]', 1)[0]["steps"] == []
    for bad in ("", "no json", "[1]", '[{"line": ""}]', '["one"] and ["two"]'):
        assert parse_answer(bad, 1) is None
    assert parse_answer('["one"]', 2) is None


def test_reword_sends_the_end_of_long_texts_and_counts_for_the_agent() -> None:
    gateway = _Endpoint(
        _provider("claude-opus-5-6", "claude-haiku-5-5"),
        answers={"claude-haiku-5-5": '[{"line": "看数据", "steps": []}]'},
    )
    result = reword(gateway, _agent("hub::claude-opus-5-6"),
                    ["old " + "x" * MAX_TEXT_CHARS + " newest"], "zh")
    assert result == {"model": "hub::claude-haiku-5-5",
                      "items": [{"line": "看数据", "steps": []}]}
    call, = gateway.calls
    assert call["context"] == "abc123"
    assert "Simplified Chinese" in call["text"]
    assert "newest" in call["text"] and "old " not in call["text"]


def test_a_second_light_model_steps_in_once() -> None:
    hub = _provider("acme/a-flash", "acme/b-flash", "acme/c-flash",
                    prices={"acme/a-flash": 1, "acme/b-flash": 2, "acme/c-flash": 3})
    gateway = _Endpoint(hub, answers={"acme/a-flash": RuntimeError("retired")})
    assert reword(gateway, _agent("hub::acme/big"), ["t"])["model"] == "hub::acme/b-flash"

    gateway = _Endpoint(hub, answers={"acme/a-flash": RuntimeError("no"),
                                      "acme/b-flash": "chatter"})
    with pytest.raises(RuntimeError):
        reword(gateway, _agent("hub::acme/big"), ["t"])
    assert len(gateway.calls) == 2


@pytest.fixture
def api(tmp_path):
    config = ApiConfigManager(db_path=tmp_path / "api.db", use_encryption=False,
                              service_name="cognithor-test", key_name="test_key")
    for user in ("owner", "stranger"):
        assert config.create_user(user, "Testpass1")
    agents = AgentManager(svc=config._svc)
    app = FastAPI()
    app.state.config_mgr = config
    app.state.agent_mgr = agents
    app.state.endpoint_mgr = _Endpoint(_provider("big", "small-flash"))
    app.include_router(agents_router.router)
    client = TestClient(app)

    def sign_in(user: str) -> None:
        token = create_access_token({"sub": user}, config,
                                    token_version=config.get_token_version(user))
        client.headers["Authorization"] = f"Bearer {token}"

    sign_in("owner")
    agent_id = client.post(
        "/agents", json={"name": "A", "model_ref": "hub::big"}).json()["agent_id"]
    return types.SimpleNamespace(
        client=client, agents=agents, endpoint=app.state.endpoint_mgr,
        sign_in=sign_in, url=f"/agents/{agent_id}/plain-words", agent_id=agent_id)


def test_the_route_rewords_and_leaves_the_agent_alone(api) -> None:
    before = vars(api.agents.get_agent(api.agent_id)).copy()
    answer = api.client.post(api.url, json={"texts": ["t"], "language": "de"})
    assert answer.status_code == 200
    assert answer.json() == {"model": "hub::small-flash",
                             "items": [{"line": "ok", "steps": []}]}
    assert "German" in api.endpoint.calls[0]["text"]
    assert vars(api.agents.get_agent(api.agent_id)) == before


def test_the_route_says_when_there_is_no_light_model(api) -> None:
    api.endpoint._providers["hub"].models = {"big": "big"}
    answer = api.client.post(api.url, json={"texts": ["t"]})
    assert (answer.status_code, answer.json()) == (200, {"model": None, "items": []})
    assert api.endpoint.calls == []


@pytest.mark.parametrize("payload", [
    {}, {"texts": []}, {"texts": "t"}, {"texts": [" "]}, {"texts": [1]},
    {"texts": ["t"] * 9}, {"texts": ["t"], "language": 1},
    {"texts": ["t"], "model": ["x"]}, {"texts": ["t"], "model": "hub::invented"},
])
def test_the_route_refuses_bad_requests(api, payload) -> None:
    assert api.client.post(api.url, json=payload).status_code == 400
    assert api.endpoint.calls == []


def test_a_failing_provider_is_a_502_without_its_details(api) -> None:
    api.endpoint.answers["small-flash"] = RuntimeError("key sk-secret refused")
    answer = api.client.post(api.url, json={"texts": ["t"]})
    assert answer.status_code == 502
    assert "sk-secret" not in json.dumps(answer.json())


def test_only_the_owner_may_use_it(api) -> None:
    api.sign_in("stranger")
    assert api.client.post(api.url, json={"texts": ["t"]}).status_code == 404
    api.client.headers.pop("Authorization")
    assert api.client.post(api.url, json={"texts": ["t"]}).status_code in (401, 403)
    assert api.endpoint.calls == []
