"""`notify` sends its configured bearer token over cleartext HTTP (#262).

`_validate_url` (``apps/notify/handler.py:95-120``) checks only that the URL is
an ``http(s)`` URL with a public host; it never couples the scheme to whether
a credential is configured. `_flush` (``:353-389``) then attaches
``Authorization: Bearer <api_key>`` unconditionally and hands the request to
the pinned opener, so the secret crosses the wire in cleartext on the very
first request. `http_api` treats that as a hard boundary (``:543-554``,
"refusing to send configured headers over cleartext"), so the policy is
inconsistent across apps. This is the initial request, not a redirect hop
(#171), a redirect SSRF (#100) or a response-side leak (#252/#255).

Per COORDINATION.md:23 the `apps/` tree is frozen for this builder, so the
file only *observes* the shipped handler: a recording opener stands in for the
network and captures request headers; no socket is opened. Observations are
state we control (header presence, result counters), never rendered wording.
The leak is pinned as a KNOWN BASELINE so a future scheme/credential guard
flips these assertions; a control keeps the observation anchored to the real
flush path.
"""

from __future__ import annotations

import datetime
import importlib.util
from pathlib import Path

from app_check import check_manifest

ROOT = Path(__file__).resolve().parent.parent
WEBHOOK = "http://93.184.216.34/hook"   # public literal IP: no DNS, no network
SECRET = "SENTINEL-NOTIFY-BEARER"


def _handler_module():
    path = ROOT / "apps" / "notify" / "handler.py"
    spec = importlib.util.spec_from_file_location("notify_handler_baseline", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Response:
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def geturl(self):
        return WEBHOOK

    def read(self, _n):
        return b"ok"


class _CaptureOpener:
    """Recording stand-in for the pinned urllib opener — never touches the wire."""

    def __init__(self, captured: list[dict]) -> None:
        self.captured = captured

    def open(self, req, timeout=None):
        self.captured.append(dict(req.headers))
        return _Response()


class _Store:
    def __init__(self) -> None:
        self.rows: dict = {}

    def all(self) -> list[dict]:
        return list(self.rows.values())

    def put(self, key: str, row: dict) -> None:
        self.rows[key] = row


def _flush_capture(module, config: dict) -> tuple[dict, list[dict]]:
    captured: list[dict] = []
    original = module._build_pinned_opener
    module._build_pinned_opener = lambda resolve, *extra: _CaptureOpener(captured)
    try:
        store = _Store()
        store.rows["e1"] = {
            "id": "e1", "status": "pending", "title": "t", "message": "m",
            "created_at": "2020-01-01 00:00:00",
        }
        result = module._flush(
            store, "agent", config,
            max_body=2000, max_queue=50, max_flush=5, timeout=5,
            allow_private=False, now=datetime.datetime.now(),
        )
    finally:
        module._build_pinned_opener = original
    return result, captured


def test_manifest_valid() -> None:
    """Control (#262): the observation stays anchored to a real app."""
    assert check_manifest("notify") == []


def test_validate_url_has_no_scheme_credential_coupling() -> None:
    """KNOWN BASELINE (#262): an http URL passes URL validation as-is."""
    module = _handler_module()
    assert module._validate_url(WEBHOOK, False) == (WEBHOOK, None)


def test_http_webhook_with_api_key_is_refused_over_cleartext() -> None:
    """REGRESSION (#262): an http webhook with a configured api_key is refused
    before any request is sent — the bearer token never crosses the wire."""
    module = _handler_module()
    result, captured = _flush_capture(
        module, {"webhook_url": WEBHOOK, "api_key": SECRET})
    assert captured == []
    assert result["success"] is False
    assert "cleartext" in result["error"]
    assert SECRET not in str(result)


def test_control_uncredentialed_http_webhook_sends_no_authorization() -> None:
    """Control (#262): no configured key means no Authorization header."""
    module = _handler_module()
    result, captured = _flush_capture(module, {"webhook_url": WEBHOOK})
    assert len(captured) == 1
    assert "Authorization" not in captured[0]
    assert result["delivered"] == 1
