"""An app-emitted ``_wait_seconds`` is advertised but inert in both paths (#313).

VISION.md names ``_wait_seconds`` as the third app-composition primitive,
alongside ``_open_tabs`` and ``_update_tabs``, and three live apps emit it
(``agent_chat.poll``, ``cron_job``, ``reminder``). Only the first two are
consumed by the shared funnel ``AppTabManager.process_tab_operations``; no
runtime reads ``_wait_seconds``, so the ``poll -> wait -> poll`` loop collapses
into back-to-back polls. A human rehearsing ``agent_chat.poll`` sees a
``wait_hint`` string but no pause to step through — a vision break.

The wait *command* is the observable control: it produces a
``finished_waiting`` outcome through the simulator's ``_dispatch``. The
app-result key produces no such outcome. Observations are structural (presence
of a wait outcome, the emitted key, the opened tab), never rendered wording,
ids or timings. Pinned as a KNOWN BASELINE so wiring the key into the shared
funnel can flip the inert assertions.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, install_app, make_services, stop_services
from core.app.app_manager import AppTabManager
from log_service import DbLogHandler

APP = "agent_chat"


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (shared harness artifact)."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


def _wait_outcomes(results: list[dict]) -> list[dict]:
    """Observable wait outcomes in a dispatch result list."""
    return [
        r for r in results
        if r.get("command") == "wait" or r.get("data", {}).get("status") == "finished_waiting"
    ]


def test_wait_command_is_observable_control() -> None:
    """Control: the brace `wait` command yields a visible wait outcome."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            outcomes = _wait_outcomes(dispatch(services, aid, {"command": "wait", "duration": 1}))
            assert len(outcomes) == 1
            assert outcomes[0]["data"]["status"] == "finished_waiting"
        finally:
            stop_services(services)


def test_app_poll_advertises_wait_but_never_schedules_one_known_baseline() -> None:
    """FIXED (#313): `_wait_seconds` is honored by the shared funnel.

    An empty-inbox `agent_chat.poll` result carries both a `wait_hint` and
    `_wait_seconds`, and the dispatch now shows a `finished_waiting` outcome —
    the human sees the hint with a pause to step through.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, APP)

            results = dispatch(services, aid, {
                "command": "execute", "app_id": APP, "action": {"op": "poll"},
            })
            execute = next(r["data"] for r in results if r.get("command") == "execute")
            assert "wait_hint" in execute
            assert execute["_wait_seconds"] == 30

            # The advertised wait is now an observable scheduling fact.
            waited = _wait_outcomes(results)
            assert len(waited) == 1
            assert waited[0]["data"]["status"] == "finished_waiting"
            assert waited[0]["data"]["duration_seconds"] == 30
        finally:
            stop_services(services)


def test_shared_funnel_ignores_app_wait_seconds_known_baseline() -> None:
    """FIXED (#313): the shared funnel consumes the wait primitive.

    ``process_tab_operations`` is the one path both dispatch modes funnel
    through. Feeding it an app result with ``_wait_seconds`` opens the emitted
    tab and returns the bounded wait — the third primitive is honored.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "write_to_file")
            mgr: AppTabManager = services["app_tab_mgr"]

            dropped, waited = mgr.process_tab_operations({
                "_wait_seconds": 30,
                "_open_tabs": [{"app_id": "write_to_file", "tab_label": "POLL"}],
            }, aid)

            labels = [r.tab_label for r in mgr.list_open_apps(aid)]
            assert "POLL" in labels
            # The wait is returned (bounded) instead of dropped.
            assert waited == 30
            assert dropped == 0
            # No wait state is recorded anywhere by the funnel.
            assert not any(r.app_id == "_wait_seconds" for r in mgr.list_open_apps(aid))
        finally:
            stop_services(services)
