"""reminder: manifest validity + one real execute through the simulator path.

One smoke per app (agent.md Testing rules): manifest check, install, open a
tab, set a 30s reminder, then advance the agent's OWN simulated clock (no real
sleeping) and observe it come due on a check. Output flows back through
_dispatch exactly as a human would drive `python main.py -s`.

Per the KNOWN BASELINE (test_apps_file_search.py), open is asserted as status
opened + app_id only; fired reminders are asserted only on the execute result.
"""

from __future__ import annotations

import datetime
import tempfile
from pathlib import Path

from app_check import check_manifest, dispatch, install_app, make_services, result_of, stop_services


def _advance_agent_clock(services: dict, seconds: int) -> None:
    """Jump the agent's simulated clock forward without a real-time sleep.

    TimeService.set_config writes the new agent_epoch to the same time_config
    table the handler reads, so the app observes exactly what a human would
    after letting the agent clock run.
    """
    cfg = services["time_svc"].get_config()
    epoch = datetime.datetime.fromisoformat(cfg.agent_epoch)
    services["time_svc"].set_config(
        agent_epoch=(epoch + datetime.timedelta(seconds=seconds)).isoformat()
    )


def test_manifest_valid() -> None:
    assert check_manifest("reminder") == []


def test_open_set_and_fires_on_agent_time() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "reminder")

            # open a tab (protocol loop step) — open result is pre-execution
            opened = result_of(dispatch(services, agent_id, {
                "command": "open",
                "app_id": "reminder",
                "tab_label": "Reminders",
            }), "open")
            assert opened["status"] == "opened"
            assert opened["app_id"] == "reminder"

            # one real set through the simulator path
            set_res = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "reminder",
                "tab_label": "Reminders",
                "action": {"action": "set", "in": "30s", "message": "zebra reminder"},
            }), "execute")
            assert set_res["success"] is True
            alarm_id = set_res["alarm_id"]
            assert alarm_id

            # advance the agent clock past the 30s delay, then observe it fire
            _advance_agent_clock(services, seconds=90)
            checked = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "reminder",
                "tab_label": "Reminders",
                "action": {"action": "check"},
            }), "execute")
            assert checked["success"] is True
            assert checked["fired_count"] >= 1
            assert any(f["alarm_id"] == alarm_id for f in checked["fired"])
        finally:
            stop_services(services)


def test_missing_message_fails_cleanly() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, "reminder")
            executed = result_of(dispatch(services, agent_id, {
                "command": "execute",
                "app_id": "reminder",
                "action": {"action": "set", "in": "10m"},
            }), "execute")
            assert executed["success"] is False
            assert executed["error"]
        finally:
            stop_services(services)
