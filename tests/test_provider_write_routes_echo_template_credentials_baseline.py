"""POST/PUT /providers echo live template credentials to every JWT holder (#282).

``_redact_provider`` (``api_service/routers/providers_router.py:15-19``) scrubs
only ``api_key`` — the #153 fix named that one field.  Open #209 pinned the two
GET routes that return the same record; it explicitly scoped its fix to GET so
"redacted values cannot clobber stored config", leaving the write routes
untouched.  But ``create_provider`` (``:47-81``) and ``update_provider``
(``:84-123``) accept arbitrary ``headers_template`` / ``body_template`` values,
store them, and hand the same weakly-redacted record straight back.  An admin
may legitimately store a live bearer token there — ``HttpProvider`` merges both
templates into every outbound chat request (``endpoint/providers.py:133,148``) —
yet both write responses return those values verbatim to any JWT holder.

This is the provider counterpart of the apps-router GET/write split (#252/#255).
COORDINATION.md:23 forbids builder edits to api_service/endpoint, so this file
only *observes* the shipped routes with recording stubs — no DB and no network.
Observation smokes: structural facts (weak redactor, JWT discarded, templates
accepted and echoed) plus real route calls whose sentinel credentials flow
through unchanged.  Pinned as a KNOWN BASELINE so extending the redactor to the
write sites flips these; controls keep #153's api_key sentinel/storage behavior
anchored to the real routes.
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
    create_provider,
    update_provider,
)
from endpoint.models import ProviderRecord

ATTACKER = "attacker-jwt-holder"
OTHER_USER = "other-jwt-holder"
BASE_URL = "https://api.legitimate-example.invalid"
API_KEY = "SECRET-API-KEY"
LIVE_HEADER = "Bearer LIVE-WRITE-LEAKED-TOKEN"
LIVE_BODY_KEY = "LEAKED-WRITE-INLINE-KEY"
NAME = "write-leak-provider"


class _Tracker:
    def __init__(self, record: ProviderRecord | None = None) -> None:
        self.record = record

    def get_provider(self, name: str):
        return self.record if self.record is not None and name == self.record.name else None

    def list_providers(self):
        return [self.record] if self.record is not None else []


class _EndpointMgr:
    """Recording stand-in for EndpointManager — no DB, no network."""

    def __init__(self, record: ProviderRecord | None = None) -> None:
        self.tracker = _Tracker(record)
        self.registered: list[ProviderRecord] = []

    def register_provider(self, record: ProviderRecord) -> None:
        self.registered.append(record)
        self.tracker.record = record


def _record() -> ProviderRecord:
    return ProviderRecord(
        name=NAME,
        api_key=API_KEY,
        base_url=BASE_URL,
        endpoint_path="v1/chat/completions",
        headers_template={"Authorization": LIVE_HEADER, "X-Benign": "harmless"},
        auth_type="bearer",
        body_template=(
            '{"model":"${model}","messages":${messages_json},'
            '"key":"' + LIVE_BODY_KEY + '"}'
        ),
    )


def _payload(name: str = NAME) -> dict:
    record = _record()
    return {
        "name": name,
        "api_key": API_KEY,
        "base_url": BASE_URL,
        "headers_template": dict(record.headers_template),
        "body_template": record.body_template,
        "auth_type": "bearer",
    }


def test_control_api_key_redaction_is_still_intact() -> None:
    """Control (#282): #153's api_key redaction still holds, so redaction works."""
    redacted = _redact_provider(_record())
    assert redacted["api_key"] == REDACTED
    assert API_KEY not in json.dumps(redacted)


def test_templates_survive_the_redactor_verbatim_known_baseline() -> None:
    """KNOWN BASELINE (#282): only api_key is scrubbed; both templates leak."""
    redacted = _redact_provider(_record())
    assert redacted["headers_template"]["Authorization"] == LIVE_HEADER
    assert redacted["headers_template"]["X-Benign"] == "harmless"
    assert LIVE_BODY_KEY in redacted["body_template"]
    assert redacted["name"] == NAME


def test_write_routes_discard_jwt_and_call_the_weak_redactor_known_baseline() -> None:
    """KNOWN BASELINE (#282): no identity check; both writes use _redact_provider."""
    for fn in (create_provider, update_provider):
        params = inspect.signature(fn).parameters
        assert "_" in params
        assert isinstance(params["_"].default, DependsParam)
        assert params["_"].default.dependency is get_current_user
        assert "current_user" not in params
        src = inspect.getsource(fn)
        assert "_redact_provider(record)" in src
        assert "headers_template" in src
        assert "body_template" in src


def test_post_write_response_echoes_both_live_credentials_known_baseline() -> None:
    """KNOWN BASELINE (#282): POST hands the stored templates straight back."""
    mgr = _EndpointMgr()
    out = asyncio.run(create_provider(_payload(), mgr, ATTACKER))
    assert out["api_key"] == REDACTED
    assert out["headers_template"]["Authorization"] == LIVE_HEADER
    assert out["headers_template"]["X-Benign"] == "harmless"
    assert LIVE_BODY_KEY in out["body_template"]


def test_put_write_response_echoes_both_live_credentials_known_baseline() -> None:
    """KNOWN BASELINE (#282): PUT hands the stored templates straight back."""
    existing = _record()
    mgr = _EndpointMgr(existing)
    out = asyncio.run(update_provider(NAME, _payload(), mgr, ATTACKER))
    assert out["api_key"] == REDACTED
    assert out["headers_template"]["Authorization"] == LIVE_HEADER
    assert LIVE_BODY_KEY in out["body_template"]


def test_any_jwt_holder_gets_the_same_leak_known_baseline() -> None:
    """KNOWN BASELINE (#282): the caller identity never changes the echo."""
    outputs = []
    for user in (ATTACKER, OTHER_USER):
        outputs.append(asyncio.run(create_provider(_payload(), _EndpointMgr(), user)))
    for out in outputs:
        assert out["headers_template"]["Authorization"] == LIVE_HEADER
        assert LIVE_BODY_KEY in out["body_template"]


def test_stored_record_keeps_real_credentials_control() -> None:
    """Control (#282): redaction is response-only — storage keeps the live values.

    A fix must redact a *copy* so a sentinel echo cannot clobber stored config
    (the #153 invariant the write routes deliberately preserve).
    """
    mgr = _EndpointMgr()
    asyncio.run(create_provider(_payload(), mgr, ATTACKER))
    stored = mgr.registered[-1]
    assert stored.api_key == API_KEY
    assert stored.headers_template["Authorization"] == LIVE_HEADER
    assert LIVE_BODY_KEY in stored.body_template


def test_put_redacted_api_key_sentinel_preserves_stored_key_control() -> None:
    """Control (#282): sending the sentinel on PUT keeps the stored key."""
    existing = _record()
    mgr = _EndpointMgr(existing)
    payload = _payload()
    payload["api_key"] = REDACTED
    asyncio.run(update_provider(NAME, payload, mgr, ATTACKER))
    assert mgr.registered[-1].api_key == API_KEY
