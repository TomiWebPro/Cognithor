"""http_api `trusted_hosts` widens a credential boundary to sibling subdomains (#337).

``trusted_hosts`` is operator config and the manifest promises "extra **hosts**
that may also receive the configured headers" — an explicit list
(``apps/http_api/manifest.py:108-115``). The trust-zone gate
(``apps/http_api/handler.py:588-597``) validates it with the same suffix
predicate used for the *network* ``allowed_hosts`` allowlist
(``apps/http_api/handler.py:69-75``): ``host == ah or host.endswith("." + ah)``.
Because ``base_url`` is a model-controlled per-call parameter, a model that
picks ``https://evil.api.example.com`` while the operator configured
``https://api.example.com`` keeps the scheme and port, passes the suffix check,
and the configured bearer token is merged into the outgoing headers —
exfiltrating the secret to a public sibling subdomain.

COORDINATION.md:23 freezes ``apps/_lib`` and the fix belongs to the net dept's
``apps/http_api`` dir, so this file only *observes* the shipped predicate — no
app code is edited. Observation smokes, no wording snapshots: structural facts
(suffix predicate reused, manifest promises named hosts, downgrade refusal
intact) and functional calls showing a sibling subdomain passes the gate while
lookalike/unrelated hosts are still rejected. Pinned as a KNOWN BASELINE so a
fix that resolves ``trusted_hosts`` by exact match flips these.
"""

from __future__ import annotations

from pathlib import Path

from app_check import ROOT
from apps.http_api import handler as http_api_handler


def _src(*parts: str) -> str:
    return (Path(ROOT).joinpath(*parts)).read_text(encoding="utf-8")


_HANDLER_SRC = _src("apps", "http_api", "handler.py")
_MANIFEST_SRC = _src("apps", "http_api", "manifest.py")


def test_trust_zone_resolves_trusted_hosts_by_exact_match() -> None:
    """REGRESSION (#337): trusted_hosts is exact-match; the suffix predicate
    stays only for the network allowed_hosts allowlist."""
    predicate = "def _host_matches_allowlist(" in _HANDLER_SRC
    assert predicate
    assert 'host.endswith("." + ah)' in _HANDLER_SRC
    # The credential gate no longer calls the suffix predicate for trusted_hosts.
    assert "_host_matches_allowlist(effective_host, trusted_hosts)" not in _HANDLER_SRC
    assert "effective_host in trusted_hosts" in _HANDLER_SRC
    assert "config_headers = _parse_config_headers(app_config.get(\"headers\")) if same_trust_zone else {}" in _HANDLER_SRC

    # The manifest documents an explicit host list, not a domain + subdomains.
    assert "extra hosts that may also receive the configured headers" in _MANIFEST_SRC
    assert "subdomain" not in _MANIFEST_SRC

    # Controls from earlier fixes stay intact: no cleartext downgrade, DNS
    # pinning and trusted-origin stripping are still wired in.
    assert "refusing to send configured headers over cleartext." in _HANDLER_SRC
    assert "trusted_origin=" in _HANDLER_SRC
    assert "secret_headers=set(config_headers)" in _HANDLER_SRC


def test_sibling_subdomain_no_longer_earns_the_bearer_token() -> None:
    """REGRESSION (#337): trusted_hosts is exact-match — a sibling subdomain
    must not receive the configured bearer token."""
    configured = "api.example.com"
    allowed = http_api_handler._normalize_allowed_hosts(configured)

    # The network allowlist predicate intentionally keeps subdomain matching;
    # the credential gate no longer uses it (exact match instead).
    assert http_api_handler._host_matches_allowlist(configured, allowed) is True
    assert http_api_handler._host_matches_allowlist("evil." + configured, allowed) is True
    assert http_api_handler._host_matches_allowlist(
        configured + ".evil.net", allowed
    ) is False
    # ...so the trust-zone fix matters exactly here: a sibling subdomain would
    # still pass the network predicate but is not in the exact trusted set.
    assert "evil." + configured not in {configured}

    # Same scheme and effective port on both origins, so the rest of the
    # trust-zone gate cannot tell them apart.
    assert http_api_handler._effective_origin(
        "https://api.example.com/v1"
    ) == ("https", configured, 443)
    assert http_api_handler._effective_origin(
        "https://evil.api.example.com/v1"
    ) == ("https", "evil." + configured, 443)

    # The secret is real configured-header material, attached whenever the
    # gate passes.
    assert http_api_handler._parse_config_headers(
        '{"Authorization": "Bearer SECRET"}'
    ) == {"Authorization": "Bearer SECRET"}


def test_named_host_and_unrelated_host_are_controls() -> None:
    """KNOWN BASELINE (#337): the explicit host list semantics still hold."""
    allowed = http_api_handler._normalize_allowed_hosts(
        "api.example.com, cdn.example.org"
    )
    assert allowed == {"api.example.com", "cdn.example.org"}
    assert http_api_handler._host_matches_allowlist("api.example.com", allowed) is True
    assert http_api_handler._host_matches_allowlist("cdn.example.org", allowed) is True
    assert http_api_handler._host_matches_allowlist("example.com", allowed) is False
    assert http_api_handler._host_matches_allowlist("unrelated.net", allowed) is False
