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


def test_delete_route_bypasses_the_manager_helper_known_baseline() -> None:
    """KNOWN BASELINE (#455): the route deletes on the tracker directly and
    never calls the manager method that drops the cached client.
    """
    src = inspect.getsource(delete_provider)
    assert "endpoint_mgr.tracker.delete_provider(name)" in src
    assert "endpoint_mgr.delete_provider(name)" not in src


def test_manager_helper_is_the_only_cache_invalidation_known_baseline() -> None:
    """Control (#455): the manager method invalidates the cache; the route skips it."""
    src = inspect.getsource(EndpointManager.delete_provider)
    assert "self._drop_provider_instance(name)" in src

    drop_src = inspect.getsource(EndpointManager._drop_provider_instance)
    assert "self._instances.pop(name, None)" in drop_src
    assert "instance.close()" in drop_src


def test_route_delete_leaves_cached_key_serving_known_baseline() -> None:
    """KNOWN BASELINE (#455): after the REST delete reports success the row is
    gone but the cached instance still holds the secret and old origin, and the
    next instance lookup returns that same live object.
    """
    mgr, tracker = _manager()
    instance = mgr._get_provider_instance(NAME)  # warm the cache
    assert instance.record.api_key == SECRET
    assert mgr._instances[NAME] is instance

    response = asyncio.run(delete_provider(NAME, endpoint_mgr=mgr, _="low-privilege-user"))

    assert response == {"deleted": True}
    assert tracker.record is None                      # DB row gone ...
    assert NAME in mgr._instances                      # ... but live object remains
    assert mgr._instances[NAME].record.api_key == SECRET
    assert mgr._instances[NAME].record.base_url == OLD_URL
    assert mgr._get_provider_instance(NAME) is instance  # next chat reuses it
