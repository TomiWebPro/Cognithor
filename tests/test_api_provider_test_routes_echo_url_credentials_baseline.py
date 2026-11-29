"""Provider "test" routes echo raw error strings carrying embedded credentials (#307).

All three test routes (``POST /providers/{name}/test`` in both its model and
status branches, and ``POST /providers/{name}/test-model/{model}``) are gated
only by ``Depends(get_current_user)`` and hand raw exception text straight back
to the caller:

* ``endpoint_mgr.test_model`` catches any exception and stores ``str(exc)`` in
  ``result["error"]`` (``endpoint/manager.py:215-216``);
* ``endpoint_mgr.check_status`` does the same into ``status.error``
  (``:185-187``);
* the routes return those values verbatim in the ``error`` field
  (``providers_router.py:156,164,172,193``).

``endpoint_path`` is free-form and often embeds a key in the query string, and
``HttpProvider``'s own bounded-read / parse ``RuntimeError`` messages interpolate
``_request_target(endpoint_path)`` verbatim (``providers.py:260,273,313``). Any
JWT holder can therefore point a test route at such a provider and read the key
back. #209/#282 redact *stored* template fields only; #286 is about routing-state
mutation — neither names this error echo.

Observation smokes, no DB or network: drive the real route functions with a stub
manager/provider whose chat raises an exception embedding a sentinel credential
in a URL, and READ the ``error`` field on all three branches. Structural checks
pin the unredacted echo sites and the JWT gate. Pinned as a KNOWN BASELINE so a
shared error-string sanitizer flips these assertions. No api_service/endpoint
edits.
"""

from __future__ import annotations

import asyncio
import inspect

from fastapi.params import Depends as DependsParam

from api_service.auth import get_current_user
from api_service.routers.providers_router import (
    test_model as route_test_model,
    test_provider as route_test_provider,
)
from endpoint.manager import EndpointManager
from endpoint.models import ProviderRecord
from endpoint.providers import HttpProvider

NAME = "credential-provider"
MODEL = "probe-model"
SECRET = "SUPERSECRET307"
SECRET_URL = f"https://example.invalid/v1/chat?api_key={SECRET}"


class _NullLog:
    def error(self, *args, **kwargs):
        pass

    def info(self, *args, **kwargs):
        pass

    def warning(self, *args, **kwargs):
        pass

    def notify(self, *args, **kwargs):
        pass


class _BoomProvider:
    """A chat stand-in whose failure embeds the configured secret URL."""

    def chat(self, messages, model=None, max_tokens=None):
        raise RuntimeError(f"Client error for url '{SECRET_URL}'")

    def close(self) -> None:
        pass


class _StubTracker:
    def __init__(self, record: ProviderRecord) -> None:
        self.record = record

    def get_provider(self, name: str) -> ProviderRecord:
        return self.record

    def save_provider(self, record: ProviderRecord) -> None:
        pass


def _manager() -> EndpointManager:
    record = ProviderRecord(
        name=NAME,
        models={MODEL: MODEL},
        active_models={MODEL: False},
        is_active=False,
    )
    mgr = EndpointManager(
        tracker=_StubTracker(record), log_service=_NullLog(), settings=object()
    )
    mgr._instances[NAME] = _BoomProvider()  # no HttpProvider construction/network
    return mgr


def test_control_all_three_test_routes_require_a_jwt() -> None:
    """Control (#307): the JWT gate still exists on every echo site."""
    for fn in (route_test_provider, route_test_model):
        params = inspect.signature(fn).parameters
        assert isinstance(params["_"].default, DependsParam)
        assert params["_"].default.dependency is get_current_user


def test_model_branch_echoes_the_embedded_credential_known_baseline() -> None:
    """KNOWN BASELINE (#307): test_model's error field carries the secret URL."""
    result = asyncio.run(
        route_test_provider(NAME, {"model": MODEL}, endpoint_mgr=_manager(), _="attacker")
    )
    assert result["available"] is False
    assert SECRET in result["error"]
    assert SECRET_URL in result["error"]


def test_check_status_branch_echoes_the_embedded_credential_known_baseline() -> None:
    """KNOWN BASELINE (#307): the status branch returns status.error verbatim."""
    result = asyncio.run(
        route_test_provider(NAME, {}, endpoint_mgr=_manager(), _="attacker")
    )
    assert result["available"] is False
    assert SECRET in result["error"]
    assert SECRET_URL in result["error"]


def test_test_model_route_echoes_the_embedded_credential_known_baseline() -> None:
    """KNOWN BASELINE (#307): the dedicated test-model route does the same."""
    result = asyncio.run(
        route_test_model(NAME, MODEL, endpoint_mgr=_manager(), _="attacker")
    )
    assert result["available"] is False
    assert SECRET in result["error"]
    assert SECRET_URL in result["error"]


def test_error_string_sources_embed_the_full_request_url_known_baseline() -> None:
    """KNOWN BASELINE (#307): the provider's own RuntimeError messages put
    the verbatim endpoint_path into the string that becomes ``error``.
    """
    src = inspect.getsource(HttpProvider)
    assert "url={self._request_target(self.record.endpoint_path)}" in src
    target_src = inspect.getsource(HttpProvider._request_target)
    assert "return p" in target_src  # absolute URL, query string and all
    assert "resp.raise_for_status()" in src


def test_routes_return_raw_errors_without_redaction_known_baseline() -> None:
    """KNOWN BASELINE (#307): no sanitizer is applied at any echo site."""
    model_src = inspect.getsource(route_test_provider)
    dedicated_src = inspect.getsource(route_test_model)
    assert '"error": str(e)' in model_src
    assert '"error": status_result.error' in model_src
    assert '"error": str(e)' in dedicated_src
    for src in (model_src, dedicated_src):
        assert "redact" not in src.lower()
        assert "REDACTED" not in src
