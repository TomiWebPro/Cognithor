"""Looking through a provider's models, and the servers on this computer."""

from __future__ import annotations

import types
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api_service.auth import create_access_token
from api_service.database import ApiConfigManager
from api_service.routers import providers_router
from endpoint import EndpointManager, local_services, model_catalog
from endpoint.light_model import name_size
from endpoint.local_services import find_local_services, local_provider
from endpoint.model_catalog import change_models, provider_offer
from endpoint.database import Tracker
from endpoint.models import ProviderRecord

_NEW = datetime.now(timezone.utc) - timedelta(days=20)


def _router_model(model_id, outputs=("text",), out="0.00001", **more):
    return {
        "id": model_id, "name": f"Maker: {model_id}", "created": int(_NEW.timestamp()),
        "description": "Good at   long work. " + "x" * 400, "context_length": 1000,
        "architecture": {"output_modalities": list(outputs)},
        "pricing": {"prompt": "0.000002", "completion": out, "input_cache_read": "0.0000002"},
        "top_provider": {"max_completion_tokens": 100}, **more,
    }


ROUTER = {"data": [
    _router_model("a/thinker-5", out="0.00002"),
    _router_model("a/thinker-5:batch"),
    _router_model("a/worker-5", out="0.000004"),
    _router_model("a/thinker-5-flash"),
    _router_model("a/thinker-5-nano"),
    _router_model("a/thinker-5-pro", out="0.0000001"),
    _router_model("a/thinker-5:free", out="0"),
    _router_model("b/painter", outputs=("image", "text")),
    _router_model("b/filmer", outputs=("video",)),
    _router_model("b/speaker", outputs=("speech",)),
    _router_model("b/index", outputs=("embeddings",)),
    _router_model("b/judge", outputs=("decisions",)),
]}

DEV = {"maker": {
    "name": "Maker", "npm": "@ai-sdk/openai-compatible", "api": "https://api.maker.test/v1",
    "models": {
        "big": {"name": "Big", "description": "The [best](https://x.test/a) `one`", "release_date": _NEW.date().isoformat(),
                "modalities": {"output": ["text"]}, "cost": {"input": 3, "output": 15},
                "limit": {"context": 200000, "output": 8000}},
        "claude-like": {"name": "Other wire", "modalities": {"output": ["text"]},
                        "provider": {"npm": "@ai-sdk/anthropic", "api": "https://api.maker.test/m"}},
        "foreign": {"name": "Needs an SDK", "modalities": {"output": ["text"]},
                    "provider": {"npm": "@ai-sdk/google"}},
        "paint": {"name": "Paint", "type": "image", "modalities": {"output": ["image"]}},
        "text-embedding-3": {"name": "Embed", "modalities": {"output": ["text"]}},
    },
}}


def _web(**answers):
    """Answers by the beginning of the address; everything else is away."""
    asked = []

    def fetch(url, headers, timeout):
        asked.append((url, headers))
        for start, answer in answers.items():
            if url.startswith({
                "router": "https://openrouter.ai/", "dev": "https://models.dev/",
                "ollama": "http://127.0.0.1:11434/api/tags",
                "ollama_own": "http://localhost:11434/api/tags",
                "ollama_v1": "http://localhost:11434/v1/models",
                "comfy": "http://127.0.0.1:8188/", "own": "https://own.test/v1/models",
            }[start]):
                return answer
        raise ConnectionError(f"nothing at {url}")

    fetch.asked = asked
    return fetch


def _record(name="openrouter", base="https://openrouter.ai/api/v1", **more):
    return ProviderRecord(name=name, base_url=base, api_key="k", **more)


def test_openrouter_offer_is_described_sorted_and_classed():
    offer = provider_offer(_record(models={"a/worker-5": "a/worker-5"}), _web(router=ROUTER))
    by_id = {m["id"]: m for m in offer["models"]}
    assert offer["source"] == "openrouter"
    assert "a/thinker-5:batch" not in by_id
    assert {k: m["kind"] for k, m in by_id.items() if k.startswith("b/")} == {
        "b/painter": "image", "b/filmer": "video", "b/speaker": "audio",
        "b/index": "embedding", "b/judge": "other",
    }
    assert by_id["b/painter"]["usable"] is False and by_id["b/painter"]["tier"] is None
    # By the name first, by the price only where the name says nothing.
    assert by_id["a/thinker-5-pro"]["tier"] == "flagship"
    assert by_id["a/thinker-5"]["tier"] == "flagship"
    assert by_id["a/worker-5"]["tier"] == "second"
    assert by_id["a/thinker-5-flash"]["tier"] == "flash"
    assert by_id["a/thinker-5-nano"]["tier"] == "flash-lite"
    first = by_id["a/thinker-5"]
    assert (first["rank"], first["input"], first["output"]) == (1, 2.0, 20.0)
    assert first["description"] == "Good at long work. " + "x" * (240 - 19) + "…"
    assert by_id["a/thinker-5:free"]["free"] is True
    assert [k for k, m in by_id.items() if m["added"]] == ["a/worker-5"]


def test_models_dev_offer_is_found_by_address_and_marks_foreign_protocols():
    offer = provider_offer(_record("my own name", "https://api.maker.test/v1"), _web(dev=DEV))
    by_id = {m["id"]: m for m in offer["models"]}
    assert offer["source"] == "models.dev"
    assert by_id["big"]["description"] == "The best one" and by_id["big"]["usable"]
    assert by_id["big"]["tier"] == "flagship"
    assert by_id["foreign"]["usable"] is False
    assert by_id["paint"]["kind"] == "image"
    assert by_id["text-embedding-3"]["kind"] == "embedding"
    assert by_id["claude-like"]["input"] is None


def test_an_unknown_server_is_asked_itself_with_its_key():
    web = _web(dev=DEV, own={"data": [{"id": "x-1"}, {"id": "bge-m3"}, "junk"]})
    offer = provider_offer(_record("mine", "https://own.test/v1"), web)
    assert offer["source"] == "provider"
    assert [(m["id"], m["usable"]) for m in offer["models"]] == [("x-1", True), ("bge-m3", False)]
    assert web.asked[-1][1]["Authorization"] == "Bearer k"
    # The public lists never see the key.
    assert all(not h for u, h in web.asked if "own.test" not in u)


def test_adding_brings_price_and_route_and_removing_leaves_nothing():
    record = _record(
        "maker", "https://api.maker.test/v1", models={"old": "old-id", "kept": "kept"},
        active_models={"old": True}, model_pricing={"old": {"input": 1}},
        model_routes={"old": {"protocol": "messages"}}, max_retries=7,
    )
    changed = change_models(record, ["big", "claude-like"], ["old"], _web(dev=DEV))
    assert changed == {"added": ["big", "claude-like"], "removed": ["old"]}
    assert record.models == {"kept": "kept", "big": "big", "claude-like": "claude-like"}
    assert record.model_pricing["big"]["output"] == 15
    assert record.model_pricing["big"]["context"] == 200000
    assert record.model_routes == {"claude-like": {
        "protocol": "messages", "base_url": "https://api.maker.test/m", "endpoint_path": "/messages",
    }}
    assert record.active_models == {} and "old" not in record.model_pricing
    assert record.max_retries == 7


@pytest.mark.parametrize("add, remove, why", [
    (["paint"], [], "cannot talk"), (["foreign"], [], "cannot talk"),
    (["nobody"], [], "does not offer"), ([], ["nobody"], "not part of"),
    (["m"] * 501, [], "At most"),
])
def test_what_cannot_work_is_refused(add, remove, why):
    with pytest.raises(ValueError, match=why):
        change_models(_record("maker", "https://api.maker.test/v1"), add, remove, _web(dev=DEV))


def test_removing_needs_no_network():
    record = _record(models={"a": "a"})
    change_models(record, [], ["a"], _web())
    assert record.models == {}


@pytest.mark.parametrize("model, size", [
    ("anthropic/claude-opus-5-6", 3), ("claude-sonnet-5-6", 2), ("claude-haiku-5-5", 1),
    ("gemini-3-flash-lite", 0), ("qwen3-8b", 1), ("llama-405b", 3), ("grok-4.7", None),
])
def test_size_by_name(model, size):
    assert name_size(model) == size


OLLAMA = {"models": [{"name": "qwen3:8b"}, {"name": "nomic-embed-text:latest"}]}
OLLAMA_V1 = {"data": [{"id": "qwen3:8b"}, {"id": "nomic-embed-text:latest"}]}


def test_local_services_are_found_and_matched_to_providers():
    web = _web(ollama=OLLAMA, comfy=["krea.safetensors"])
    found = find_local_services([_record("home", "http://127.0.0.1:11434/v1/")], web)
    assert found == [
        {"id": "ollama", "label": "Ollama", "kind": "chat", "connectable": True, "app": None, "tasks": [],
         "models": ["qwen3:8b", "nomic-embed-text:latest"], "provider": "home", "added": []},
        {"id": "comfyui", "label": "ComfyUI", "kind": "image", "connectable": False,
         "app": "local_tools", "tasks": ["draw"],
         "models": ["krea.safetensors"], "provider": None, "added": []},
    ]
    assert find_local_services([], _web()) == []


def test_another_program_at_the_port_is_not_mistaken_for_the_service():
    """Several of them share 5000, 8000 and 8080 with all kinds of servers."""
    for answer in ({}, [], {"data": [{"id": "x"}]}, {"status": "up"}, {"title": "Shop"}, "hello", None):
        found = {s["id"] for s in find_local_services([], lambda *_: answer)}
        assert not found & {"llamacpp", "textgen", "speaches", "searxng", "n8n", "fooocus", "swarmui", "kokoro",
                            "vllm", "localai", "alltalk", "qdrant", "chroma", "jupyter", "homeassistant"}
    answers = {
        "llamacpp": {"data": [{"id": "q", "owned_by": "llamacpp"}]}, "textgen": {"model_name": "q"},
        "speaches": {"data": [{"id": "q", "task": "text-to-speech"}]}, "swarmui": {"session_id": "1"},
        "searxng": {"engines": [], "categories": []}, "n8n": {"status": "ok"},
        "fooocus": {"title": "Fooocus 2.5"}, "kokoro": {"voices": ["af_heart"]},
        "sdwebui": [{"title": "q"}], "invokeai": {"models": [{"name": "q", "type": "main"}]},
        "koboldcpp": {"data": [{"id": "q", "owned_by": "koboldcpp"}]}, "jan": {"data": [{"id": "q"}]},
        "vllm": {"data": [{"id": "q", "owned_by": "vllm"}]}, "localai": {"backends": [], "loaded_models": []},
        "gpt4all": {"data": [{"id": "q"}]}, "alltalk": {"status": "success", "voices": ["q"]},
        "qdrant": {"title": "qdrant - vector search engine"}, "chroma": {"nanosecond heartbeat": 1},
        "jupyter": {"version": "2.1"}, "homeassistant": {"name": "Home Assistant"},
        "lmstudio": {"data": [{"id": "q"}]}, "ollama": {"models": [{"name": "q"}]}, "comfyui": ["q"],
    }
    assert set(answers) == set(local_services.SERVICES)
    for name, service in local_services.SERVICES.items():
        def web(url, *_, here=service["at"] + service["path"], answer=answers[name]):
            if url != here:
                raise ConnectionError
            return answer
        # Found, and not taken for another one that lives at the same port.
        assert [s["id"] for s in find_local_services([], web)] == [name]


def test_a_local_service_becomes_a_free_provider_without_a_key():
    record = local_provider("ollama", _web(ollama_v1=OLLAMA_V1))
    assert record.models == {"qwen3:8b": "qwen3:8b"}
    assert record.auth_type == "none" and record.api_key is None
    assert record.model_pricing["qwen3:8b"]["output"] == 0.0
    with pytest.raises(ValueError):
        local_provider("comfyui", _web())


class _NullLog:
    def __getattr__(self, name):
        return lambda *args, **kwargs: None


@pytest.fixture
def api(tmp_path, monkeypatch):
    web = _web(router=ROUTER, ollama=OLLAMA, ollama_v1=OLLAMA_V1)
    monkeypatch.setattr(model_catalog, "_http_get_json", web)
    monkeypatch.setattr(local_services, "local_json", web)
    model_catalog._cache.clear()
    config = ApiConfigManager(
        db_path=tmp_path / "api.db", use_encryption=False,
        service_name="cognithor-test", key_name="test_key",
    )
    assert config.create_user("visitor", "Visitorpass1")
    log = _NullLog()
    gateway = EndpointManager(
        tracker=Tracker(svc=config._svc, log_service=log), log_service=log, settings=object())
    gateway.register_provider(_record(headers_template={"X-Token": "hidden"}))
    app = FastAPI()
    app.include_router(providers_router.router)
    app.state.config_mgr, app.state.endpoint_mgr = config, gateway

    def client(user):
        token = create_access_token(
            {"sub": user}, config, token_version=config.get_token_version(user))
        return TestClient(app, headers={"Authorization": f"Bearer {token}"})

    yield types.SimpleNamespace(
        admin=client("admin"), visitor=client("visitor"), gateway=gateway, web=web)
    model_catalog._cache.clear()


def test_api_look_add_and_remove(api):
    offer = api.admin.get("/providers/openrouter/catalog")
    assert offer.status_code == 200 and "hidden" not in offer.text
    assert api.gateway.tracker.get_provider("openrouter").models == {}

    answer = api.admin.post("/providers/openrouter/models", json={"add": ["a/worker-5"]})
    assert answer.json()["added"] == ["a/worker-5"]
    assert answer.json()["provider"]["api_key"] == providers_router.REDACTED
    stored = api.gateway.tracker.get_provider("openrouter")
    assert stored.models == {"a/worker-5": "a/worker-5"} and stored.api_key == "k"
    assert stored.headers_template == {"X-Token": "hidden"}
    # The long public list is fetched once.
    assert len(api.web.asked) == 1

    api.admin.post("/providers/openrouter/models", json={"remove": ["a/worker-5"]})
    assert api.gateway.tracker.get_provider("openrouter").models == {}


def test_api_says_what_is_wrong(api):
    post = api.admin.post
    assert api.admin.get("/providers/nobody/catalog").status_code == 404
    assert post("/providers/nobody/models", json={}).status_code == 404
    assert post("/providers/openrouter/models", json={"add": "a"}).status_code == 422
    refused = post("/providers/openrouter/models", json={"add": ["b/painter"]})
    assert refused.status_code == 400 and "b/painter" in refused.json()["detail"]
    api.gateway.register_provider(_record("away", "https://own.test/v1"))
    assert api.admin.get("/providers/away/catalog").status_code == 502


def test_api_local_services(api):
    assert [s["id"] for s in api.admin.get("/local-services").json()] == ["ollama"]
    assert api.admin.post("/local-services/ollama/connect").status_code == 200
    # A second time it only adds what is new and keeps what was set.
    stored = api.gateway.tracker.get_provider("ollama")
    stored.max_concurrent = 4
    api.gateway.register_provider(stored)
    api.admin.post("/local-services/ollama/connect")
    stored = api.gateway.tracker.get_provider("ollama")
    assert stored.max_concurrent == 4 and list(stored.models) == ["qwen3:8b"]
    assert api.admin.get("/local-services").json()[0]["provider"] == "ollama"
    assert api.admin.post("/local-services/comfyui/connect").status_code == 400
    assert api.admin.post("/local-services/elsewhere/connect").status_code == 404
    api.gateway.register_provider(_record("ollama", "https://own.test/v1"))
    assert api.admin.post("/local-services/ollama/connect").status_code == 400


def test_ollama_in_its_own_dialect_is_listed_too():
    record = _record("ollama", "http://localhost:11434", endpoint_path="/api/chat")
    offer = provider_offer(record, _web(ollama_own=OLLAMA))
    assert [(m["id"], m["usable"], m["free"]) for m in offer["models"]] == [
        ("qwen3:8b", True, True), ("nomic-embed-text:latest", False, True)]


def _seeded(tmp_path, log=None):
    return Tracker(db_path=tmp_path / "e.db", use_encryption=False, log_service=log or _NullLog())


def test_a_fresh_start_has_todays_models(tmp_path):
    tracker = _seeded(tmp_path)
    models = {m for p in tracker.list_providers() for m in p.models}
    assert models and not [m for m in models if "gpt-4" in m or "claude-3" in m or "llama3" in m]
    for provider in tracker.list_providers():
        assert set(provider.model_pricing) == set(provider.models)
        assert all(p["context"] >= 1_000_000 for p in provider.model_pricing.values())


def test_only_untouched_presets_are_renewed(tmp_path):
    tracker = _seeded(tmp_path)
    former = {"openai": ["gpt-4o", "gpt-4o-mini", "text-embedding-3-small"],
              "openrouter": ["openai/gpt-4o-mini", "anthropic/claude-3.5-sonnet", "openai/gpt-4o"],
              "ollama": ["llama3", "llava"], "anthropic": ["claude-sonnet-4-20250514", "my-own"]}
    for name, models in former.items():
        record = tracker.get_provider(name)
        record.models = {m: m for m in models}
        record.model_pricing = {}
        record.api_key = "k" if name == "openrouter" else None
        tracker.save_provider(record)
    tracker.record_usage(provider="ollama", model="llama3", input_tokens=1, output_tokens=1)
    tracker._svc.execute("DELETE FROM schema_version WHERE version = 4")
    tracker = _seeded(tmp_path)
    got = {p.name: list(p.models) for p in tracker.list_providers()}
    assert "gpt-4o" not in got["openai"] and "gpt-6.2-sol" in got["openai"]
    # With a key they may be in use: nothing is taken away.
    assert {"openai/gpt-4o", "anthropic/claude-opus-5.6"} <= set(got["openrouter"])
    assert got["ollama"] == ["llama3"]
    assert got["anthropic"] == ["claude-sonnet-4-20250514", "my-own"]


def test_api_is_for_the_administrator(api):
    for method, path in [
        ("get", "/providers/openrouter/catalog"), ("post", "/providers/openrouter/models"),
        ("get", "/local-services"), ("post", "/local-services/ollama/connect"),
    ]:
        assert getattr(api.visitor, method)(path, **({"json": {}} if method == "post" else {})).status_code == 403
