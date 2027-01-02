"""Agents on the user's own ChatGPT plan, with a stand-in for OpenAI."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jose import jwk, jwt

from endpoint import EndpointManager, Message
from endpoint.chatgpt_plan import API_URL, AUTH_TYPE, PlanError, _challenge
from endpoint.database import Tracker
from endpoint.providers import HttpProvider
from log_service import LogService
from log_service.database import LogDatabase

_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_PRIVATE = _KEY.private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
).decode()
_PUBLIC = jwk.construct(_KEY.public_key(), "RS256").to_dict()
_ALL = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"


class OpenAi:
    """Answers as OpenAI's pages say it does."""

    def __init__(self):
        self.asked: list[tuple[str, dict | None, dict]] = []
        self.nonce = ""
        self.sub = "user-1"
        self.scope = _ALL
        self.renew = (200, {"access_token": "token-2", "refresh_token": "renew-2", "expires_in": 3600})
        self.claims: dict = {}

    def __call__(self, url, form, headers):
        self.asked.append((url, form, headers))
        if url.endswith("/jwks.json"):
            return 200, {"keys": [{k: v if isinstance(v, str) else v.decode() for k, v in _PUBLIC.items()}]}
        if url.endswith("/revoke"):
            return 200, {}
        if url.endswith("/models"):
            return 200, {"models": [
                {"slug": "gpt-6.2-sol", "display_name": "GPT-6.2 Sol", "visibility": "list", "context_window": 400000},
                {"slug": "gpt-6.2-luna", "display_name": "GPT-6.2 Luna", "visibility": "list"},
                {"slug": "hidden", "display_name": "Hidden", "visibility": "hide"},
            ]}
        if form["grant_type"] == "refresh_token":
            return self.renew
        who = {
            "iss": "https://auth.openai.com", "aud": form["client_id"], "sub": self.sub,
            "email": "someone@example.com", "nonce": self.nonce, "exp": time.time() + 600, **self.claims,
        }
        return 200, {
            "access_token": "token-1", "refresh_token": "renew-1", "expires_in": 3600,
            "scope": self.scope, "id_token": jwt.encode(who, _PRIVATE, algorithm="RS256"),
        }


@pytest.fixture(scope="module")
def manager(tmp_path_factory):
    folder = tmp_path_factory.mktemp("plan")
    log = LogService(database=LogDatabase(db_path=folder / "log.db", use_encryption=False))
    tracker = Tracker(db_path=folder / "db.db", use_encryption=False, log_service=log)
    manager = EndpointManager(tracker=tracker, log_service=log)
    yield manager
    manager.close()


@pytest.fixture
def made(manager):
    web = OpenAi()
    manager.chatgpt._send = web
    yield manager, web
    manager.chatgpt.sign_out()
    manager.chatgpt._save({})
    manager.delete_provider("chatgpt")


def _open(web: OpenAi, page: dict, **answer) -> tuple[int, str, dict]:
    """What the browser does: reads the page's address, then is sent back."""
    asked = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(page["url"]).query))
    web.nonce = asked["nonce"]
    back = {"code": "code-1", "state": asked["state"], "client_id": "oaiapp_1", **answer}
    url = asked["redirect_uri"] + "?" + urllib.parse.urlencode({k: v for k, v in back.items() if v})
    try:
        with urllib.request.urlopen(url, timeout=5) as reply:
            return reply.status, reply.read().decode(), asked
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode(), asked


def test_signing_in_makes_a_provider_with_the_models_of_the_account(made):
    manager, web = made
    status, _, asked = _open(web, manager.chatgpt.start())
    assert status == 200
    assert asked["client_id"] == "dynamic_agent_client" and asked["agent_name_hint"] == "Cognithor"
    assert asked["redirect_uri"].startswith("http://127.0.0.1:")
    exchange = web.asked[0][1]
    assert exchange["client_id"] == "oaiapp_1"
    assert _challenge(exchange["code_verifier"]) == asked["code_challenge"]

    now = manager.chatgpt.status()
    assert now["signed_in"] and now["allowed"] and not now["waiting"] and now["problem"] is None
    assert "token" not in json.dumps(now) and "renew" not in json.dumps(now)
    record = manager.tracker.get_provider("chatgpt")
    assert record.auth_type == AUTH_TYPE and record.api_key is None
    assert list(record.models) == ["gpt-6.2-sol", "gpt-6.2-luna"]
    assert record.model_pricing["gpt-6.2-sol"] == {"name": "GPT-6.2 Sol", "context": 400000}

    # Signing in again keeps the registration and this computer's name.
    _, _, again = _open(web, manager.chatgpt.start(), client_id=None)
    assert again["client_id"] == "oaiapp_1" and "agent_name_hint" not in again
    assert again["ext_agent_host_id"] == asked["ext_agent_host_id"]
    assert len([p for p in manager.tracker.list_providers() if p.auth_type == AUTH_TYPE]) == 1


@pytest.mark.parametrize("answer, claims, scope, why", [
    ({"state": "guessed"}, {}, _ALL, None),
    ({"error": "access_denied"}, {}, _ALL, "not allowed"),
    ({"iss": "https://example.com"}, {}, _ALL, "did not come from OpenAI"),
    ({"client_id": None}, {}, _ALL, "registration"),
    ({}, {"nonce": "old"}, _ALL, "another sign-in"),
    ({}, {"aud": "oaiapp_2"}, _ALL, "could not be checked"),
    ({}, {}, "openid email offline_access", "not allowed"),
])
def test_an_answer_that_is_not_right_lets_nobody_in(made, answer, claims, scope, why):
    manager, web = made
    web.claims, web.scope = claims, scope
    status, text, _ = _open(web, manager.chatgpt.start(), **answer)
    assert status >= 400
    now = manager.chatgpt.status()
    if why is None:
        assert now["waiting"] and now["problem"] is None
    else:
        assert why in now["problem"]
    assert manager.tracker.get_provider("chatgpt") is None
    with pytest.raises(PlanError):
        manager.chatgpt.access_token()


def test_another_account_needs_to_be_asked_for(made):
    manager, web = made
    _open(web, manager.chatgpt.start())
    web.sub = "user-2"
    status, text, _ = _open(web, manager.chatgpt.start())
    assert status == 400 and "another ChatGPT account" in text
    _, _, asked = _open(web, manager.chatgpt.start(other_account=True), client_id="oaiapp_2")
    assert asked["client_id"] == "dynamic_agent_client"
    assert manager.chatgpt._load()["client_id"] == "oaiapp_2"


def test_the_sign_in_renews_itself_and_ends_cleanly(made):
    manager, web = made
    plan = manager.chatgpt
    _open(web, plan.start())
    assert plan.access_token() == "token-1"
    plan._save({**plan._load(), "expires_at": time.time() + 30})
    assert plan.access_token() == "token-2" and plan._load()["refresh_token"] == "renew-2"

    plan._save({**plan._load(), "expires_at": 0})
    web.renew = (503, {})
    with pytest.raises(PlanError, match="could not be reached"):
        plan.access_token()
    assert plan.status()["signed_in"]
    web.renew = (400, {"error": "invalid_grant"})
    with pytest.raises(PlanError, match="Sign in again"):
        plan.access_token()
    assert not plan.status()["signed_in"]

    _open(web, plan.start())
    assert plan.sign_out() == {"signed_in": False, "ended_at_openai": True}
    kept = json.dumps(plan._load())
    assert "token" not in kept and "renew" not in kept and "@" not in kept


def _events(*events) -> bytes:
    return b"".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n".encode() for e in events)


_GOOD = _events(
    {"type": "response.created", "response": {}},
    {"type": "response.reasoning_summary_text.delta", "delta": "Hm."},
    {"type": "response.output_text.delta", "delta": "Hel"},
    {"type": "response.output_text.delta", "delta": "lo"},
    {"type": "response.completed", "response": {"usage": {
        "input_tokens": 90, "output_tokens": 7, "input_tokens_details": {"cached_tokens": 64}}}},
)


def _provider(made, answer) -> tuple[HttpProvider, list[httpx.Request]]:
    manager, web = made
    _open(web, manager.chatgpt.start())
    # A changed record must not send the token elsewhere.
    record = manager.tracker.get_provider("chatgpt")
    record.base_url = "https://example.com/v1"
    record.headers_template = {"X-Extra": "1"}
    manager.register_provider(record)
    provider = manager._get_provider_instance("chatgpt")
    sent: list[httpx.Request] = []

    def reply(request):
        sent.append(request)
        return answer

    provider._get_client = lambda: httpx.Client(transport=httpx.MockTransport(reply))
    return provider, sent


def test_an_answer_streams_and_goes_only_to_openai(made):
    provider, sent = _provider(made, httpx.Response(200, content=_GOOD))
    seen = []
    text, usage = provider.chat(
        [Message("system", "Be brief."), Message("user", "hi")], "gpt-6.2-sol",
        on_delta=lambda kind, part: seen.append((kind, part)),
    )
    assert text == "Hello" and usage.reasoning_content == "Hm."
    assert (usage.input_tokens, usage.output_tokens, usage.cache_read_tokens, usage.cost) == (90, 7, 64, 0.0)
    assert seen == [("reasoning", "Hm."), ("content", "Hel"), ("content", "lo")]
    request = sent[0]
    assert str(request.url) == API_URL + "/responses"
    assert request.headers["authorization"] == "Bearer token-1" and "x-extra" not in request.headers
    assert json.loads(request.content) == {
        "model": "gpt-6.2-sol", "input": [{"role": "user", "content": "hi"}],
        "instructions": "Be brief.", "store": False, "stream": True,
    }


@pytest.mark.parametrize("answer, why", [
    (httpx.Response(429, json={"error": {"code": "subscription_sharing_usage_limit_exceeded"}}), "limit"),
    (httpx.Response(403, json={"error": {"code": "subscription_sharing_user_not_eligible"}}), "may not"),
    (httpx.Response(400, json={"detail": "bad token-1"}), "redacted"),
    (httpx.Response(200, content=_events({"type": "response.failed", "response": {
        "error": {"code": "server_error", "message": "oops"}}})), "oops"),
    (httpx.Response(200, content=_events({"type": "response.output_text.delta", "delta": "Hal"})), "broke off"),
])
def test_what_goes_wrong_is_said_once_and_plainly(made, answer, why):
    provider, sent = _provider(made, answer)
    with pytest.raises(PlanError, match=why) as error:
        provider.chat([Message("user", "hi")], "gpt-6.2-sol")
    assert len(sent) == 1 and "token-1" not in str(error.value)
