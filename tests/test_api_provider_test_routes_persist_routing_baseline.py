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


def test_failed_test_persists_deactivation_into_routing_state() -> None:
    """KNOWN BASELINE (#286): a failed probe flips active_models + is_active."""
    mgr, record, tracker, instance = _manager(output_tokens=0)
    result = mgr.test_model(NAME, MODEL)

    assert result["available"] is False
    assert "Expected 1 token, got 0" in result["error"]
    assert record.active_models[MODEL] is False
    assert record.is_active is False
    assert tracker.saved == [record]
    assert instance.closed is True


def test_passed_test_persists_activation_into_routing_state() -> None:
    """KNOWN BASELINE (#286): a one-token probe marks the model/provider active."""
    mgr, record, tracker, _ = _manager(output_tokens=1, is_active=False)
    result = mgr.test_model(NAME, MODEL)

    assert result["available"] is True
    assert record.active_models[MODEL] is True
    assert record.is_active is True
    assert tracker.saved == [record]


def test_test_model_source_writes_the_fields_routing_reads() -> None:
    """KNOWN BASELINE (#286): the health check writes the routing fields."""
    src = inspect.getsource(EndpointManager.test_model)
    assert 'record.active_models[model_name] = result["available"]' in src
    assert "any(record.active_models.values())" in src
    assert "record.is_active = any_active" in src
    assert "self.tracker.save_provider(record)" in src
    assert "self._drop_provider_instance(name)" in src


def test_get_active_provider_selects_on_those_same_fields() -> None:
    """KNOWN BASELINE (#286): production routing is driven by those fields."""
    src = inspect.getsource(Tracker.get_active_provider)
    assert "active_models" in src
    assert "json_each" in src  # selects a provider whose any model value == 1
    assert "is_active = 1" in src  # fallback selection


def test_both_test_routes_call_test_model_without_a_read_only_flag() -> None:
    """KNOWN BASELINE (#286): an authorized probe still persists routing state.

    #339 added the admin gate (``require_admin``) to these routes; that does
    not fix #286 — the operator's health probe still writes active_models /
    is_active because neither route has a read-only/persist flag.
    """
    for fn in (route_test_provider, route_test_model):
        src = inspect.getsource(fn)
        assert "endpoint_mgr.test_model(" in src, fn.__name__
        assert "Depends(get_current_user)" in src, fn.__name__
        assert "require_admin" in src, fn.__name__  # #339 admin gate
        assert "persist" not in src, fn.__name__
