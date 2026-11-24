"""Resilience smoke: alarm progression and context-window build edge branches.

agent.md makes the simulator the contract: the agent's world is rebuilt from
open tabs every turn, and alarms wake it through the scheduler daemon. Sibling
files exercise healthy scheduler ticks and the deployed no-tiktoken window
accounting; this file covers the two branches they never reach:

* ``AlarmScheduler._run`` swallowing a failing tick and continuing to tick —
  one bad tick must not end the daemon or stop later alarms firing;
* ``get_agent_context`` with a real tokenizer installed — the two-pass
  accounting must display a count equal to the tokens of the final window.

Observations are scheduler liveness, tick counts and token counts, never the
wording of a rendered context.
"""

from __future__ import annotations

import json
import logging
import tempfile
import time
from pathlib import Path

from app_check import make_services, stop_services
from core.app import app_manager
from core.time.scheduler import AlarmScheduler
from log_service import DbLogHandler
import pytest


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (harness artifact, see siblings)."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


class _WordEncoder:
    """Tiny stand-in for a real tiktoken encoder: one token per whitespace word."""

    def encode(self, text: str) -> list[str]:
        return text.split()


def test_scheduler_keeps_ticking_after_a_failing_tick() -> None:
    """A single exception in _tick is isolated; the daemon survives and resumes."""
    with tempfile.TemporaryDirectory() as tmp:
        services, _ = make_services(Path(tmp))
        sched = None
        try:
            sched = AlarmScheduler(
                services["svc"], services["time_svc"], services["agent_mgr"],
                interval=0.01,
            )
            real_tick = sched._tick
            calls: list[int] = []

            def flaky_tick() -> None:
                calls.append(1)
                if len(calls) == 1:
                    raise RuntimeError("one bad tick")
                real_tick()

            sched._tick = flaky_tick
            sched.start()

            deadline = time.monotonic() + 3.0
            while len(calls) < 3 and time.monotonic() < deadline:
                time.sleep(0.02)

            assert len(calls) >= 3          # the loop resumed after the raise
            assert sched.is_running is True  # the daemon was not marked stopped
            assert sched._thread is not None and sched._thread.is_alive()
        finally:
            if sched is not None:
                sched.stop()
                if sched._thread is not None:
                    sched._thread.join(timeout=2)
            stop_services(services)


def test_window_build_with_tokenizer_displays_actual_token_count(monkeypatch) -> None:
    """With an encoder installed, the CW figure equals the final window's count."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            encoder = _WordEncoder()
            monkeypatch.setattr(app_manager, "_TIKTOKEN_ENCODING", encoder)
            mgr = services["app_tab_mgr"]

            ctx = mgr.get_agent_context(
                aid, show_context_window=True, context_window=4096,
                notes_manager=services["notes_manager"],
            )

            cw_tabs = [t for t in mgr.list_open_apps(aid) if t.app_id == "__context_window__"]
            assert len(cw_tabs) == 1
            used = json.loads(cw_tabs[0].params)["used_tokens"]
            assert used > 0
            # Two-pass accounting: the displayed count must match the tokens of
            # the very context that was returned (issue #017's invariant).
            assert used == len(encoder.encode(ctx))
        finally:
            stop_services(services)
