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


def test_provider_test_routes_are_async_with_unoffloaded_sync_calls_known_baseline() -> None:
    """KNOWN BASELINE (#458): both routes are coroutines that invoke the
    synchronous gateway inline, with no threadpool offload.
    """
    assert inspect.iscoroutinefunction(_test_provider_route)
    assert inspect.iscoroutinefunction(_test_model_route)

    src = inspect.getsource(_test_provider_route)
    assert "endpoint_mgr.test_model(name, model_name)" in src
    assert "endpoint_mgr.check_status(name)" in src

    for src in (
        inspect.getsource(_test_provider_route),
        inspect.getsource(_test_model_route),
    ):
        assert "run_in_threadpool" not in src
        assert "to_thread" not in src


def test_manager_status_helpers_are_sync_and_call_chat_inline_known_baseline() -> None:
    """KNOWN BASELINE (#458): the gateway methods the routes call are plain
    ``def`` (not awaitable) and invoke ``instance.chat`` directly.
    """
    for method in (EndpointManager.check_status, EndpointManager.test_model):
        assert not inspect.iscoroutinefunction(method)
        assert "instance.chat(" in inspect.getsource(method)


def test_http_provider_chat_streams_through_a_blocking_client_known_baseline() -> None:
    """KNOWN BASELINE (#458): the chat call at the bottom of the stack uses a
    synchronous ``httpx.Client``, so it blocks whichever thread calls it.
    """
    assert not inspect.iscoroutinefunction(HttpProvider.chat)
    assert "with client.stream(" in inspect.getsource(HttpProvider.chat)
    assert "return httpx.Client(" in inspect.getsource(HttpProvider._build_client)
