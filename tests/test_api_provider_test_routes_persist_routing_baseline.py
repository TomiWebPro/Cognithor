"""A "test" provider route rewrites the production routing table (#286).

``EndpointManager.test_model`` (``endpoint/manager.py:195-225``) is a health
check that writes its verdict into the *shared* state production chat reads:
``record.active_models[model_name]``, ``record.is_active`` (from
``any(active_models.values())``), ``self.tracker.save_provider(record)`` and
``self._drop_provider_instance(name)``.  ``get_active_provider``
(``endpoint/database.py:305-330``) selects a provider by exactly those fields
on every agent chat call, so a route named "test" silently reroutes the whole
fleet.  Both routes (``providers_router.py:137-156`` and ``:177-193``) call
``test_model`` guarded only by ``Depends(get_current_user)`` — no admin check,
no ``persist=False`` separation between test and production state.

Observation smokes, no DB and no network: a stub tracker/provider lets us watch
a deliberately failed test persist ``available:false`` into ``active_models``
and flip ``is_active`` off; structural checks confirm the test path writes the
same fields production routing selects on and that both routes are reachable
by any JWT holder.  Pinned as a KNOWN BASELINE so a frozen-layer fix that makes
testing read-only flips these assertions.  No api_service/endpoint edits.
"""

from __future__ import annotations

import inspect

from api_service.routers.providers_router import (
    test_model as route_test_model,
    test_provider as route_test_provider,
)
from endpoint.database import Tracker
from endpoint.manager import EndpointManager
from endpoint.models import ProviderRecord
from endpoint.providers import UsageInfo

NAME = "probe-provider"
MODEL = "probe-model"


class _NullLog:
    def error(self, *args, **kwargs):
        pass

    def info(self, *args, **kwargs):
        pass

    def warning(self, *args, **kwargs):
        pass

    def notify(self, *args, **kwargs):
        pass


class _StubTracker:
    """Records the exact record handed to save_provider without any DB."""

    def __init__(self, record: ProviderRecord) -> None:
        self.record = record
        self.saved: list[ProviderRecord] = []

    def get_provider(self, name: str) -> ProviderRecord:
        return self.record

    def save_provider(self, record: ProviderRecord) -> None:
        self.saved.append(record)


class _StubProvider:
    """A health-check chat returning a controllable token count, no socket."""

    def __init__(self, output_tokens: int) -> None:
        self.output_tokens = output_tokens
        self.closed = False

    def chat(self, messages, model=None, max_tokens=None):
        return "", UsageInfo(output_tokens=self.output_tokens)

    def close(self) -> None:
        self.closed = True


def _manager(output_tokens: int, is_active=True):
    record = ProviderRecord(
        name=NAME,
        models={MODEL: MODEL},
        active_models={MODEL: True},
        is_active=is_active,
    )
    tracker = _StubTracker(record)
    # A truthy settings sentinel skips EndpointSettings' DB/file-backed init;
    # test_model never reads settings, so no real config/log service is needed.
    mgr = EndpointManager(
        tracker=tracker, log_service=_NullLog(), settings=object()
    )
    instance = _StubProvider(output_tokens)
    mgr._instances[NAME] = instance  # avoid HttpProvider construction / network
    return mgr, record, tracker, instance


def test_failed_test_leaves_routing_state_untouched() -> None:
    """Fixed (#286): a failed probe reports available:false but changes nothing."""
    mgr, record, tracker, instance = _manager(output_tokens=0)
    result = mgr.test_model(NAME, MODEL)

    assert result["available"] is False
    assert "Expected at least 1 token, got 0" in result["error"]
    assert record.active_models[MODEL] is True  # unchanged
    assert record.is_active is True  # unchanged
    assert tracker.saved == []
    assert instance.closed is True  # half-open client still dropped


def test_passed_test_leaves_routing_state_untouched() -> None:
    """Fixed (#286): a passing probe reports available:true but changes nothing."""
    mgr, record, tracker, _ = _manager(output_tokens=1, is_active=False)
    result = mgr.test_model(NAME, MODEL)

    assert result["available"] is True
    assert record.active_models[MODEL] is True  # was already True in fixture
    assert record.is_active is False  # unchanged — activation needs PUT
    assert tracker.saved == []


def test_test_model_source_writes_no_routing_fields() -> None:
    """Fixed (#286): the health check computes a verdict without persisting it."""
    src = inspect.getsource(EndpointManager.test_model)
    assert 'record.active_models[model_name] = result["available"]' not in src
    assert "record.is_active = any_active" not in src
    assert "self.tracker.save_provider(record)" not in src
    assert "self._drop_provider_instance(name)" in src


def test_get_active_provider_selects_on_those_same_fields() -> None:
    """KNOWN BASELINE (#286): production routing is driven by those fields."""
    src = inspect.getsource(Tracker.get_active_provider)
    assert "active_models" in src
    assert "json_each" in src  # selects a provider whose any model value == 1
    assert "is_active = 1" in src  # fallback selection


def test_both_test_routes_call_test_model_without_persisting() -> None:
    """Fixed (#286): the operator's health probe cannot persist routing state —
    the manager no longer writes, so no route flag is needed. Both routes call
    the (read-only) probe off the event loop behind the admin gate.
    """
    for fn in (route_test_provider, route_test_model):
        src = inspect.getsource(fn)
        assert "run_in_threadpool(endpoint_mgr.test_model" in src, fn.__name__
        assert "Depends(get_current_user)" in src, fn.__name__
        assert "require_admin" in src, fn.__name__  # #339 admin gate
