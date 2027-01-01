"""An absolute `endpoint_path` is sent verbatim as the provider request URL (#183).

``HttpProvider.chat`` builds the request target straight from the stored
``endpoint_path`` string (``endpoint/providers.py:144-159``: ``url =
self.record.endpoint_path`` then ``client.stream("POST", url, ...)``).  With
httpx, an absolute URL overrides the client's ``base_url`` entirely, and
``_build_client`` (``:207-211``) sets only ``base_url`` + timeouts — no
destination resolution or policy anywhere in ``endpoint/``.  The configured
Bearer/header auth is attached to that URL, so the provider-test routes become
a blind SSRF proxy against internal hosts (e.g. 169.254.169.254).

Observation smokes: structural only — capture the exact URL and headers handed
to the HTTP client and never open a socket.  The current behavior is pinned as
a KNOWN BASELINE so adding destination validation flips these assertions; a
control proves a relative path is likewise never resolved or pinned.
"""

from __future__ import annotations

import json

from endpoint.models import Message, ProviderRecord
from endpoint.providers import HttpProvider

BASE_URL = "https://api.legitimate-example.invalid"
LINK_LOCAL = "http://169.254.169.254/latest/meta-data/"
API_KEY = "SSRF-SENTINEL-API-KEY"


class _NullLog:
    def error(self, *args, **kwargs):
        pass

    def info(self, *args, **kwargs):
        pass

    def warning(self, *args, **kwargs):
        pass


class _Resp:
    encoding = "utf-8"
    status_code = 200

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


def _provider(endpoint_path: str):
    record = ProviderRecord(
        name="ssrf-probe",
        base_url=BASE_URL,
        endpoint_path=endpoint_path,
        api_key=API_KEY,
        auth_type="bearer",
        headers_template={},
        body_template='{"model":"${model}","messages":${messages_json}}',
        response_content_path="choices.0.message.content",
        response_usage_input_path="usage.prompt_tokens",
        response_usage_output_path="usage.completion_tokens",
    )
    provider = HttpProvider(record, log_service=_NullLog())
    client = _Client()
    provider._get_client = lambda: client
    return provider, client


def _chat(provider: HttpProvider) -> None:
    provider.chat([Message(role="user", content="hi")], model="m")


def test_absolute_endpoint_path_to_blocked_host_is_rejected() -> None:
    """REGRESSION (#183): an absolute link-local path never reaches the wire."""
    import pytest
    provider, client = _provider(LINK_LOCAL)
    with pytest.raises(RuntimeError, match="Blocked provider target"):
        _chat(provider)
    assert client.calls == []


def test_absolute_off_host_path_is_rejected() -> None:
    """REGRESSION (#183): an absolute path to another public host is refused."""
    import pytest
    provider, client = _provider("https://attacker.example.invalid/collect")
    with pytest.raises(RuntimeError, match="Blocked provider target"):
        _chat(provider)
    assert client.calls == []


def test_configured_auth_is_attached_only_to_validated_url() -> None:
    """REGRESSION (#183): the Bearer key rides only to a validated same-host URL."""
    provider, client = _provider("https://api.legitimate-example.invalid/v1/chat")
    _chat(provider)
    headers = client.calls[0][2]["headers"]
    assert headers["Authorization"] == f"Bearer {API_KEY}"
    assert headers["Content-Type"] == "application/json"


def test_relative_path_is_joined_deterministically() -> None:
    """REGRESSION (#183): a relative path is joined onto base_url, never
    reinterpreted as absolute.
    """
    provider, client = _provider("v1/chat/completions")
    _chat(provider)
    assert client.calls[0][1] == BASE_URL + "/v1/chat/completions"
