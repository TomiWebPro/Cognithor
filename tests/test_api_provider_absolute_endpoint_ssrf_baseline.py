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


def test_absolute_endpoint_path_overrides_base_url_verbatim() -> None:
    """KNOWN BASELINE (#183): an absolute link-local path is the request URL."""
    provider, client = _provider(LINK_LOCAL)
    _chat(provider)
    assert len(client.calls) == 1
    method, url, _ = client.calls[0]
    assert method == "POST"
    assert url == LINK_LOCAL
    assert BASE_URL not in url


def test_configured_auth_is_attached_to_the_unvalidated_url() -> None:
    """KNOWN BASELINE (#183): the provider's Bearer key rides to that URL."""
    provider, client = _provider(LINK_LOCAL)
    _chat(provider)
    headers = client.calls[0][2]["headers"]
    assert headers["Authorization"] == f"Bearer {API_KEY}"
    assert headers["Content-Type"] == "application/json"


def test_relative_path_is_also_never_resolved_or_pinned() -> None:
    """Control (#183): a relative path is handed over unresolved, too.

    There is no destination policy on either path — the client receives the
    raw string and httpx resolves it.  This proves the absolute case above is
    a missing validation, not a deliberate relative-path join.
    """
    provider, client = _provider("v1/chat/completions")
    _chat(provider)
    assert client.calls[0][1] == "v1/chat/completions"
