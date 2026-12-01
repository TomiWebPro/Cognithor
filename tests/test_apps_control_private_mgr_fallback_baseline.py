"""run_control / run_compose private-manager tab fallback (#273) — observation smoke.

Both control apps' ``_live_tabs`` helpers try the sanctioned
``ctx.list_open_tabs(...)`` first, but wrap it in a bare ``except Exception``
that silently falls back to ``ctx._agent_app_mgr.list_open_apps(...)``. That
fallback target does not exist: ``list_open_apps`` lives only on
``AppTabManager``; ``AgentAppManager`` has no such method. The inner
``AttributeError`` is swallowed too, so a transient fault in the sanctioned
accessor renders as "no tabs" with no error the human can see — and if the
method were ever added, the fallback would hand back raw
``AgentOpenAppRecord`` objects instead of the sanctioned plain dicts.

Observation smokes: structural facts only (the fallback target is absent, the
sanctioned accessor is attempted, and the fault yields an empty list with no
raised error), never wording. The dead silent fallback is pinned as a KNOWN
BASELINE so removing it or surfacing the error flips these assertions.
"""

from __future__ import annotations

import importlib
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from core.app.app_manager import AgentAppManager, AppHandlerContext


class _FaultingContext:
    """A handler context whose sanctioned tab accessor always raises."""

    def __init__(self, agent_app_mgr):
        self._agent_app_mgr = agent_app_mgr
        self.calls = 0

    def list_open_tabs(self, agent_id, max_tabs=None):
        self.calls += 1
        raise RuntimeError("transient list_open_tabs fault")


def _live_tabs_for(app_id):
    module = importlib.import_module(f"apps.{app_id}.handler")
    return module._live_tabs


def test_private_manager_fallback_target_is_dead() -> None:
    """KNOWN BASELINE (#273): the private fallback method does not exist."""
    assert not hasattr(AgentAppManager, "list_open_apps")
    # The sanctioned accessor lives on AppHandlerContext, not the private mgr.
    assert callable(getattr(AppHandlerContext, "list_open_tabs", None))


@pytest.mark.parametrize("app_id", ["run_control", "run_compose"])
def test_live_tabs_fault_is_silently_swallowed(app_id: str) -> None:
    """FIXED (#273): no dead private fallback — an accessor fault propagates.

    The human rehearsing in the simulator now sees the error instead of a
    silent empty tab view.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            ctx = _FaultingContext(services["agent_app_mgr"])

            live = None
            with pytest.raises(RuntimeError, match="transient list_open_tabs fault"):
                live = _live_tabs_for(app_id)(ctx, aid)

            # The sanctioned path was attempted once and the fault surfaced.
            assert ctx.calls == 1
            assert live is None
        finally:
            stop_services(services)
