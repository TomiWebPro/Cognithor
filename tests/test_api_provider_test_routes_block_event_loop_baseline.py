"""Provider "test" routes are ``async def`` but run blocking HTTP (#458).

``test_provider`` and ``test_model`` in ``api_service/routers/providers_router.py``
call ``EndpointManager.test_model`` / ``check_status`` straight from the coroutine;
those helpers call ``HttpProvider.chat`` synchronously, which streams through a
blocking ``httpx.Client``. FastAPI keeps ``async def`` bodies on the event loop,
so one slow/trickling provider request parks every coroutine in the process —
``/health``, ``/token``, alarm dispatch, agent chat — for up to the 120 s idle
timeout (or indefinitely against a trickle).

Observation smokes, no wording snapshots: structural facts pinning the async
route / sync gateway boundary and the blocking client, so offloading the calls
to a threadpool or making the routes plain ``def`` flips these. No api_service
or endpoint edits.
"""

from __future__ import annotations

import inspect

from api_service.routers.providers_router import (
    test_model as _test_model_route,
)
from api_service.routers.providers_router import (
    test_provider as _test_provider_route,
)
from endpoint.manager import EndpointManager
from endpoint.providers import HttpProvider


def test_provider_test_routes_offload_sync_calls_to_a_threadpool() -> None:
    """Fixed (#458): both routes await the synchronous gateway in a worker
    thread, so the event loop stays responsive during slow provider I/O.
    """
    assert inspect.iscoroutinefunction(_test_provider_route)
    assert inspect.iscoroutinefunction(_test_model_route)

    provider_src = inspect.getsource(_test_provider_route)
    assert "await run_in_threadpool(endpoint_mgr.test_model" in provider_src
    assert "await run_in_threadpool(endpoint_mgr.check_status" in provider_src

    model_src = inspect.getsource(_test_model_route)
    assert "await run_in_threadpool(endpoint_mgr.test_model" in model_src


def test_manager_status_helpers_are_sync_and_call_chat_inline() -> None:
    """Unchanged (#458): the gateway methods stay synchronous — the routes now
    offload them instead of calling them on the event loop thread.
    """
    for method in (EndpointManager.check_status, EndpointManager.test_model):
        assert not inspect.iscoroutinefunction(method)
        assert "instance.chat(" in inspect.getsource(method)


def test_http_provider_chat_streams_through_a_blocking_client() -> None:
    """Unchanged (#458): chat still uses a synchronous httpx.Client — it now
    always runs inside the routes' worker-thread offload.
    """
    assert not inspect.iscoroutinefunction(HttpProvider.chat)
    assert "with client.stream(" in inspect.getsource(HttpProvider.chat)
    assert "return httpx.Client(" in inspect.getsource(HttpProvider._build_client)
