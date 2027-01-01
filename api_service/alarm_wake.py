"""Durable alarm -> wake-run outbox (issue #342).

``AlarmScheduler`` only flips ``agent_alarms.triggered`` and may wake an idle
agent's status; nothing used to start an agent run. This module adds the
missing middle: a small **durable** queue in the already-open service DB, keyed
by ``(agent_id, alarm_id)`` so a repeated scheduler tick, a second scheduler
thread, or an API restart can never enqueue the same alarm twice.

Durability choice: SQLite outbox table in the same DB as the alarms (not an
in-memory deque). It survives a process restart and gives the unique-key
guard for free. Delivery is **at-least-once**: a row left in ``running`` when
the process died is reset to ``pending`` on startup (up to
``MAX_ATTEMPTS``), then executed through the same bounded production runner
the REST API uses. Everything here is queue plumbing; it never touches an
alarm row or a provider itself.
"""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Optional

logger = logging.getLogger(__name__)

WAKE_TABLE = "agent_wake_runs"
PENDING = "pending"
RUNNING = "running"
COMPLETED = "completed"
FAILED = "failed"
SKIPPED = "skipped"
ABANDONED = "abandoned"

MAX_ATTEMPTS = 3
# The scheduler signals the worker after enqueue. Poll as a fallback for
# external producers and transient database errors.
DEFAULT_POLL_SECONDS = 2.0


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def wake_detail(outcome: dict) -> Optional[str]:
    """The outbox ``detail`` for one wake outcome.

    Keeps the historical ``turns=N`` prefix and appends the runner's
    corrective-hint counters when the summary carries them: the hint counts
    exist only in the run summary the worker receives, so dropping them here
    loses them forever (no run row or event stream is kept for a wake).
    """
    detail = outcome.get("reason") or outcome.get("error")
    if detail is None and "turn_count" in outcome:
        detail = f"turns={outcome.get('turn_count', 0)}"
        hints = outcome.get("hints")
        if isinstance(hints, dict):
            detail += " hints=" + json.dumps(
                hints, sort_keys=True, separators=(",", ":"))
    return detail


@dataclass(frozen=True)
class WakeItem:
    """One queued alarm-triggered wake run."""

    agent_id: str
    alarm_id: str
    alarm_time: str
    time_type: str
    message: str


class AlarmWakeQueue:
    """Idempotent, durable outbox of pending alarm wake runs.

    ``enqueue`` is safe to call from the scheduler thread: it is one
    ``INSERT OR IGNORE`` and never blocks on a run. The primary key
    ``(agent_id, alarm_id)`` is the idempotency guard.
    """

    def __init__(self, svc, table: str = WAKE_TABLE):
        self._svc = svc
        self._table = table
        self._lock = threading.Lock()
        self._init_db()

    def _init_db(self) -> None:
        self._svc.execute_script(f"""
            CREATE TABLE IF NOT EXISTS {self._table} (
                agent_id    TEXT NOT NULL,
                alarm_id    TEXT NOT NULL,
                alarm_time  TEXT NOT NULL DEFAULT '',
                time_type   TEXT NOT NULL DEFAULT 'agent',
                message     TEXT NOT NULL DEFAULT '',
                status      TEXT NOT NULL DEFAULT '{PENDING}',
                attempts    INTEGER NOT NULL DEFAULT 0,
                detail      TEXT,
                enqueued_at TEXT NOT NULL,
                started_at  TEXT,
                finished_at TEXT,
                PRIMARY KEY (agent_id, alarm_id)
            );
            CREATE INDEX IF NOT EXISTS idx_{self._table}_status
                ON {self._table}(status, enqueued_at);
        """)
        # At-least-once recovery: a run interrupted by shutdown/crash is put
        # back once, bounded by MAX_ATTEMPTS so a poison alarm cannot loop.
        self._svc.execute(
            f"""UPDATE {self._table}
                SET status = ?, started_at = NULL
                WHERE status = ? AND attempts < ?""",
            (PENDING, RUNNING, MAX_ATTEMPTS),
        )
        self._svc.execute(
            f"""UPDATE {self._table}
                SET status = ?, detail = COALESCE(detail, 'interrupted'),
                    finished_at = ?
                WHERE status = ?""",
            (ABANDONED, _now(), RUNNING),
        )

    def enqueue(self, alarm: dict) -> bool:
        """Queue one wake run; returns True only for the first enqueue."""
        agent_id = str(alarm.get("agent_id") or alarm.get("agent") or "")
        alarm_id = str(alarm.get("id") or alarm.get("alarm_id") or "")
        if not agent_id or not alarm_id:
            logger.warning("Alarm wake enqueue ignored, missing ids: %r", alarm)
            return False
        with self._lock:
            cursor = self._svc.execute(
                f"""INSERT OR IGNORE INTO {self._table}
                    (agent_id, alarm_id, alarm_time, time_type, message,
                     status, attempts, enqueued_at)
                    VALUES (?, ?, ?, ?, ?, ?, 0, ?)""",
                (
                    agent_id,
                    alarm_id,
                    str(alarm.get("alarm_time") or ""),
                    str(alarm.get("time_type") or "agent"),
                    str(alarm.get("message") or ""),
                    PENDING,
                    _now(),
                ),
            )
            return cursor.rowcount > 0

    def claim_next(self) -> Optional[WakeItem]:
        """Atomically move the oldest pending row to ``running``."""
        with self._lock:
            row = self._svc.query_one(
                f"""SELECT * FROM {self._table}
                    WHERE status = ? ORDER BY enqueued_at, alarm_id LIMIT 1""",
                (PENDING,),
            )
            if row is None:
                return None
            cursor = self._svc.execute(
                f"""UPDATE {self._table}
                    SET status = ?, started_at = ?, attempts = attempts + 1
                    WHERE agent_id = ? AND alarm_id = ? AND status = ?""",
                (RUNNING, _now(), row["agent_id"], row["alarm_id"], PENDING),
            )
            if cursor.rowcount == 0:  # another consumer won the race
                return None
        return WakeItem(
            agent_id=row["agent_id"],
            alarm_id=row["alarm_id"],
            alarm_time=row["alarm_time"],
            time_type=row["time_type"],
            message=row["message"],
        )

    def finish(self, item: WakeItem, status: str, detail: Optional[str] = None) -> None:
        with self._lock:
            self._svc.execute(
                f"""UPDATE {self._table}
                    SET status = ?, detail = ?, finished_at = ?
                    WHERE agent_id = ? AND alarm_id = ?""",
                (status, detail, _now(), item.agent_id, item.alarm_id),
            )

    def status_of(self, agent_id: str, alarm_id: str) -> Optional[str]:
        row = self._svc.query_one(
            f"SELECT status FROM {self._table} WHERE agent_id = ? AND alarm_id = ?",
            (agent_id, alarm_id),
        )
        return row["status"] if row is not None else None

    def detail_of(self, agent_id: str, alarm_id: str) -> Optional[str]:
        row = self._svc.query_one(
            f"SELECT detail FROM {self._table} WHERE agent_id = ? AND alarm_id = ?",
            (agent_id, alarm_id),
        )
        return row["detail"] if row is not None else None

    def count(self, status: Optional[str] = None) -> int:
        if status is None:
            row = self._svc.query_one(f"SELECT COUNT(*) AS n FROM {self._table}")
        else:
            row = self._svc.query_one(
                f"SELECT COUNT(*) AS n FROM {self._table} WHERE status = ?",
                (status,),
            )
        return int(row["n"]) if row is not None else 0


class AlarmWakeWorker:
    """Single-threaded consumer (concurrency = 1) for queued wake runs.

    ``execute`` is the shared production path (``run_alarm_wake``); any
    exception from it is logged, recorded as ``failed`` and never reaches
    the alarm scheduler thread. ``run_once`` is public so tests can drain
    deterministically without sleeping on the daemon loop.
    """

    def __init__(
        self,
        queue: AlarmWakeQueue,
        execute: Callable[[WakeItem], dict],
        poll_interval: float = DEFAULT_POLL_SECONDS,
        name: str = "alarm-wake-worker",
    ):
        self._queue = queue
        self._execute = execute
        self._poll_interval = poll_interval
        self._name = name
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._wake = threading.Event()

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(
            target=self._run, daemon=True, name=self._name)
        self._thread.start()
        logger.info("AlarmWakeWorker started")

    def stop(self) -> None:
        self._running = False
        self._wake.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=2.0)
        logger.info("AlarmWakeWorker stopped")

    @property
    def is_running(self) -> bool:
        return self._running

    def notify(self) -> None:
        """Wake the consumer so a fresh enqueue is claimed immediately."""
        self._wake.set()

    def run_once(self) -> Optional[str]:
        """Claim and execute at most one queued run; return its final status."""
        item = self._queue.claim_next()
        if item is None:
            return None
        status, detail = FAILED, None
        try:
            outcome = self._execute(item) or {}
            status = str(outcome.get("status") or COMPLETED)
            detail = wake_detail(outcome)
        except Exception as exc:
            status = FAILED
            detail = f"{type(exc).__name__}: {exc}"
            logger.exception(
                "Alarm wake run failed for agent=%s alarm=%s",
                item.agent_id, item.alarm_id,
            )
        try:
            self._queue.finish(item, status, detail)
        except Exception:
            # Losing the result write must not kill the worker; startup
            # recovery will put the row back for one more bounded attempt.
            logger.exception(
                "Failed to record alarm wake outcome for agent=%s alarm=%s",
                item.agent_id, item.alarm_id,
            )
        return status

    def _run(self) -> None:
        while self._running:
            self._wake.clear()
            if not self._running:
                return
            try:
                status = self.run_once()
            except Exception:
                logger.exception("AlarmWakeWorker loop error")
                status = None
            if status is None:
                self._wake.wait(self._poll_interval)
