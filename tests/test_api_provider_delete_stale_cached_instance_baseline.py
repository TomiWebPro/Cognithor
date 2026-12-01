"""``DELETE /providers/{name}`` drops the DB row but not the cached ``HttpProvider`` (#455).

``api_service/routers/providers_router.py`` deletes via
``endpoint_mgr.tracker.delete_provider(name)`` instead of the manager's
``delete_provider()`` helper that also calls ``_drop_provider_instance()``.
``EndpointManager._get_provider_instance()`` caches by name and a cache hit
never re-reads the tracker, so the cached instance keeps ``record.api_key`` and
keeps attaching ``Authorization: Bearer <key>`` to every chat. The next agent
turn (``runner.py`` passes the model-ref provider name to ``endpoint_mgr.chat``)
therefore keeps using the revoked credential and old destination indefinitely.

Observation smokes, no wording snapshots: structural facts (which delete path
the route takes, and that the manager helper is the one that invalidates the
cache) plus a functional call through the real route with a stub tracker that
warms the cache, deletes the row, and READS the surviving cached instance.
Pinned as a KNOWN BASELINE so a route that calls ``endpoint_mgr.delete_provider``
flips these. No api_service/endpoint edits.
"""

from __future__ import annotations

import asyncio
import inspect

import pytest

from api_service.routers.providers_router import delete_provider
from endpoint.manager import EndpointManager
from endpoint.models import ProviderRecord

NAME = "revoked"
OLD_URL = "https://old.example"
SECRET = "SECRET455"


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
    """In-memory tracker: retains/deletes the one record so the cache path is observable."""

    def __init__(self, record: ProviderRecord) -> None:
        self.record = record

    def get_provider(self, name: str) -> ProviderRecord:
        return self.record

    def delete_provider(self, name: str) -> bool:
        if self.record is None:
            return False
        self.record = None
        return True


def _manager() -> tuple[EndpointManager, _StubTracker]:
    record = ProviderRecord(name=NAME, api_key=SECRET, base_url=OLD_URL)
    tracker = _StubTracker(record)
    mgr = EndpointManager(tracker=tracker, log_service=_NullLog(), settings=object())
    return mgr, tracker


def test_delete_route_uses_the_manager_helper() -> None:
    """Fixed (#455): the route deletes through the manager, which drops the
    cached client as well as the tracker row.
    """
    src = inspect.getsource(delete_provider)
    assert "endpoint_mgr.tracker.delete_provider(name)" not in src
    assert "endpoint_mgr.delete_provider(name)" in src


def test_manager_helper_is_the_only_cache_invalidation() -> None:
    """Control (#455): the manager method invalidates the cache — and the route
    now calls it.
    """
    src = inspect.getsource(EndpointManager.delete_provider)
    assert "self._drop_provider_instance(name)" in src

    drop_src = inspect.getsource(EndpointManager._drop_provider_instance)
    assert "self._instances.pop(name, None)" in drop_src
    assert "instance.close()" in drop_src


def test_route_delete_drops_the_cached_instance() -> None:
    """Fixed (#455): after the REST delete the row is gone AND the cached
    instance is closed and evicted, so the next lookup cannot reuse the
    revoked credential.
    """
    mgr, tracker = _manager()
    instance = mgr._get_provider_instance(NAME)  # warm the cache
    assert instance.record.api_key == SECRET
    assert mgr._instances[NAME] is instance

    response = asyncio.run(delete_provider(NAME, endpoint_mgr=mgr, _="low-privilege-user"))

    assert response == {"deleted": True}
    assert tracker.record is None      # DB row gone ...
    assert NAME not in mgr._instances   # ... and live object evicted
    with pytest.raises(ValueError, match="Unknown provider"):
        mgr._get_provider_instance(NAME)  # next chat fails closed, not stale
