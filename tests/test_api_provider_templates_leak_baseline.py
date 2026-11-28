"""GET /providers returns live headers_template / body_template credentials to every JWT holder (#209).

``_redact_provider`` (``api_service/routers/providers_router.py:15-19``) scrubs
only ``api_key`` — the #153 fix named that one field.  Both GET routes
(``:26-44``) return that same record to *any* holder of a valid JWT; they bind
the identity to ``_`` and never compare it to an owner.  Yet ``HttpProvider``
merges ``headers_template`` into every outbound request and substitutes
``body_template`` into the request body (``endpoint/providers.py:133,148-155``),
so a literal token stored there is a live credential, not inert config.

Observation smokes, no DB or network: (1) structural — inspect the real GET
route signatures and their use of ``_redact_provider``; (2) functional — call
the real route functions with recording stubs and attacker identities, watching
sentinel credentials flow through unchanged; (3) liveness — capture the exact
outbound headers/body built from the same record with a no-socket client.
Current behavior is pinned as a KNOWN BASELINE so adding redaction flips these
assertions; a control proves ``api_key`` redaction (#153) still holds.
"""

from __future__ import annotations

import asyncio
import inspect
import json

from fastapi.params import Depends as DependsParam

from api_service.auth import get_current_user
from api_service.routers.providers_router import (
    REDACTED,
    _redact_provider,
    get_provider,
    list_providers,
)
from endpoint.models import Message, ProviderRecord
from endpoint.providers import HttpProvider

ATTACKER = "attacker"
OTHER_USER = "other-jwt-holder"
BASE_URL = "https://api.legitimate-example.invalid"
API_KEY = "SECRET-API-KEY"
LIVE_HEADER = "Bearer LIVE-LEAKED-TOKEN"
LIVE_BODY_KEY = "LEAKED-INLINE-KEY"


class _NullLog:
    def error(self, *args, **kwargs):
        pass

    def info(self, *args, **kwargs):
        pass

    def warning(self, *args, **kwargs):
        pass


class _Tracker:
    def __init__(self, record: ProviderRecord) -> None:
        self.record = record

    def list_providers(self):
        return [self.record]

    def get_provider(self, name: str):
        return self.record if name == self.record.name else None


class _EndpointMgr:
    def __init__(self, record: ProviderRecord) -> None:
        self.tracker = _Tracker(record)


class _Resp:
    encoding = "utf-8"

    def __init__(self) -> None:
        payload = {
            "choices": [{"message": {"content": "ok"}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
        }
        self._body = json.dumps(payload).encode("utf-8")

    def raise_for_status(self) -> None:
        pass

    def iter_bytes(self):
        yield self._body


class _Stream:
    def __init__(self, resp: _Resp) -> None:
        self._resp = resp

    def __enter__(self) -> _Resp:
        return self._resp

    def __exit__(self, *exc) -> bool:
        return False


class _Client:
    """A no-network client that records exactly what chat() asks it to send."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict]] = []

    def stream(self, method: str, url: str, **kwargs):
        self.calls.append((method, url, dict(kwargs)))
        return _Stream(_Resp())


def _record() -> ProviderRecord:
    return ProviderRecord(
        name="leaky-provider",
        api_key=API_KEY,
        base_url=BASE_URL,
        endpoint_path="v1/chat/completions",
        headers_template={"X-Custom-Token": LIVE_HEADER, "X-Benign": "harmless"},
        auth_type="bearer",
        body_template=(
            '{"model":"${model}","messages":${messages_json},'
            '"key":"' + LIVE_BODY_KEY + '"}'
        ),
        response_content_path="choices.0.message.content",
        response_usage_input_path="usage.prompt_tokens",
        response_usage_output_path="usage.completion_tokens",
    )


def test_control_api_key_is_still_redacted() -> None:
    """Control (#209): #153's api_key redaction is intact, so redaction works."""
    redacted = _redact_provider(_record())
    assert redacted["api_key"] == REDACTED
    assert API_KEY not in json.dumps(redacted)


def test_live_templates_survive_redaction_verbatim() -> None:
    """KNOWN BASELINE (#209): only api_key is scrubbed; both templates leak."""
    redacted = _redact_provider(_record())
    assert redacted["headers_template"]["X-Custom-Token"] == LIVE_HEADER
    assert redacted["headers_template"]["X-Benign"] == "harmless"
    assert LIVE_BODY_KEY in redacted["body_template"]
    assert redacted["name"] == "leaky-provider"


def test_both_get_routes_bind_jwt_to_underscore_and_call_redactor() -> None:
    """KNOWN BASELINE (#209): no identity check; both routes share the weak redactor."""
    for fn in (list_providers, get_provider):
        params = inspect.signature(fn).parameters
        assert "_" in params
        assert isinstance(params["_"].default, DependsParam)
        assert params["_"].default.dependency is get_current_user
        assert "_redact_provider" in inspect.getsource(fn)


def test_any_jwt_holder_reads_both_live_credentials() -> None:
    """KNOWN BASELINE (#209): the attacker identity changes nothing in either GET."""
    record = _record()
    mgr = _EndpointMgr(record)
    for user in (ATTACKER, OTHER_USER):
        listed = asyncio.run(list_providers(mgr, user))
        detail = asyncio.run(get_provider(record.name, mgr, user))
        for out in (listed[0], detail):
            assert out["headers_template"]["X-Custom-Token"] == LIVE_HEADER
            assert LIVE_BODY_KEY in out["body_template"]
            assert out["api_key"] == REDACTED


def test_leaked_header_and_body_are_live_on_outbound_requests() -> None:
    """KNOWN BASELINE (#209): the leaked values are sent on every chat call."""
    provider = HttpProvider(_record(), log_service=_NullLog())
    client = _Client()
    provider._get_client = lambda: client
    provider.chat([Message(role="user", content="hi")], model="m")

    assert len(client.calls) == 1
    _, _, kwargs = client.calls[0]
    assert kwargs["headers"]["X-Custom-Token"] == LIVE_HEADER
    assert kwargs["headers"]["Authorization"] == f"Bearer {API_KEY}"
    assert LIVE_BODY_KEY in json.dumps(kwargs["json"])
