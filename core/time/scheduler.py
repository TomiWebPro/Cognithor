from __future__ import annotations

import json
import logging
import threading
from typing import TYPE_CHECKING, Optional

from core.agent.command_input import scheduler_wake_observation

if TYPE_CHECKING:
    from secure_db_service import SecureDbService
    from core.time.time_service import TimeService
    from agents_service import AgentManager

logger = logging.getLogger(__name__)


class AlarmScheduler:
    """Background daemon thread that monitors alarms at accurate times.

    Periodically checks all non-triggered alarms against the current
    agent-simulated time. When an alarm fires:
      - Marks it triggered in the DB
      - If the agent status is 'idle', sets it to 'active' (wakes it)
      - Calls the optional ``on_alarm`` callback (issue #342) so a wake run
        can be queued without blocking this loop
      - Logs the event

    The AgentRunner still picks up triggered alarms on its next run() call
    via AlarmService.get_triggered_alarms().
    """

    def __init__(
        self,
        svc: SecureDbService,
        time_svc: TimeService,
        agent_mgr: Optional = None,
        interval: float = 1.0,
        on_alarm: Optional = None,
        past_actions_svc=None,
    ):
        self._svc = svc
        self._time_svc = time_svc
        self._agent_mgr = agent_mgr
        self._interval = interval
        self._on_alarm = on_alarm
        # Issue #276: the idle->active flip happens outside tabs, so the
        # simulator can neither drive nor observe it. Recording a compact
        # wake row makes the transition visible in the rebuilt world through
        # the shared __past_actions__ tier on both dispatch paths. Optional
        # so manager-less callers keep working; a record failure is logged
        # and never kills the scheduler loop.
        self._past_actions_svc = past_actions_svc
        self._running = False
        self._stopped = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._running:
            logger.warning("AlarmScheduler already running")
            return
        self._running = True
        self._stopped.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="alarm-scheduler")
        self._thread.start()
        logger.info("AlarmScheduler started (interval=%.1fs)", self._interval)

    def stop(self) -> None:
        # Wait for a check that is under way: whoever stops the scheduler may
        # close, move or reopen its database next, and a thread that is still
        # reading it then can crash the whole process.
        self._running = False
        self._stopped.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=5.0)
            if thread.is_alive():
                logger.warning("AlarmScheduler is still busy after 5 seconds")
        logger.info("AlarmScheduler stopped")

    @property
    def is_running(self) -> bool:
        return self._running

    def _run(self) -> None:
        while self._running:
            try:
                self._tick()
            except Exception:
                logger.exception("AlarmScheduler tick error")
            self._stopped.wait(self._interval)

    def _tick(self) -> None:
        now = self._time_svc.now().isoformat()

        # Issue #301: the scheduler owns only its wake marker
        # (scheduler_woken), never the agent-facing `triggered` transition.
        # Flipping `triggered` here consumed the fresh ring before either
        # dispatch path could render the full [Alarm Ringing!] banner, so the
        # agent only ever saw the bare-id compact reminder. A turn's
        # check_alarms still fires these rows (triggered = 0 still matches),
        # and the wake/callback still happen exactly once per alarm.
        rows = self._svc.query(
            """SELECT * FROM agent_alarms
             WHERE scheduler_woken = 0 AND alarm_time <= ?
             ORDER BY alarm_time ASC""",
            (now,),
        )

        for r in rows:
            alarm_id = r["id"]
            agent_id = r["agent_id"]
            message = r["message"] or "(no message)"

            cursor = self._svc.execute(
                "UPDATE agent_alarms SET scheduler_woken = 1 WHERE id = ? AND scheduler_woken = 0",
                (alarm_id,),
            )
            if cursor.rowcount == 0:
                continue

            logger.info(
                "Alarm %s fired for agent %s: %s",
                alarm_id, agent_id, message,
            )

            if self._agent_mgr is not None:
                agent = self._agent_mgr.get_agent(agent_id)
                if agent is not None and getattr(agent, "status", "active") == "idle":
                    self._agent_mgr.update_agent(agent_id, status="active")
                    logger.info(
                        "Woke agent %s from idle due to alarm %s",
                        agent_id, alarm_id,
                    )
                    if self._past_actions_svc is not None:
                        try:
                            self._past_actions_svc.record_action(
                                agent_id, "assistant",
                                json.dumps(scheduler_wake_observation(alarm_id)),
                                time_svc=self._time_svc,
                            )
                        except Exception:
                            logger.exception(
                                "Scheduler wake record failed for agent %s",
                                agent_id,
                            )

            # Issue #342: hand the fired alarm to the wake-run outbox. The
            # callback is enqueue-only and is wrapped so a queue/DB failure
            # can never kill the scheduler loop or skip later alarms.
            if self._on_alarm is not None:
                try:
                    self._on_alarm({
                        "id": alarm_id,
                        "agent_id": agent_id,
                        "alarm_time": r["alarm_time"],
                        "time_type": r["time_type"],
                        "message": r["message"] or "",
                    })
                except Exception:
                    logger.exception(
                        "Alarm wake enqueue failed for alarm %s (agent %s)",
                        alarm_id, agent_id,
                    )
