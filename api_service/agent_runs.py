"""Production agent-run wiring (issue #340).

Tiny glue between the FastAPI app state and the existing ``AgentRunner``:

* :func:`build_agent_runner` constructs the single runtime from the services
  the API already owns (no second runtime, no core changes).
* :class:`AgentRunRegistry` keeps a bounded, thread-safe snapshot of recent
  runs so ``GET /agents/{id}/runs/{run_id}`` and cancellation can see a run
  that executes in a worker thread.

Nothing here calls a provider itself; ``EndpointManager.chat`` remains the only
gateway.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from core.agent.command_input import is_paused
from core.agent.runner import AgentRunner
from core.time.alarm_service import build_alarm_notification

from .run_events import RunEventLog

logger = logging.getLogger(__name__)

# Q03/08 defaults sweep (iter 268, hy4-flash realworld N=6/arm): 6 turns
# truncated 4/6 legitimate runs (2/6 pass); 12 turns passed 6/6 with the
# longest run finishing at exactly 12 turns, and 20 added no gain. Caps stay
# high ceilings (MAX_TURNS_CAP=60) against outrageous inputs.
DEFAULT_MAX_TURNS = 12
MAX_TURNS_CAP = 60
# Q03/08 defaults sweep (iter 273, hy4-flash realworld): 12/26 passing runs
# exceeded 120 s (range 78.4-157.0 s, mean 116.0 s), leaving 120 s on a
# knife-edge against the raised DEFAULT_MAX_TURNS=12 and DEFAULT_MAX_TOKENS=32768.
# MAX_TIMEOUT_SECONDS=1800.0 stays unchanged as the high ceiling.
DEFAULT_TIMEOUT_SECONDS = 300.0
MAX_TIMEOUT_SECONDS = 1800.0
MAX_GOAL_CHARS = 262144
MAX_SYSTEM_PROMPT_CHARS = 65536


def max_goal_chars() -> int:
    """Goal clamp for API runs (E11b sweep: env-overridable per server process).

    ``COGNITHOR_MAX_GOAL_CHARS`` lets the defaults sweep compare the
    production 4,000-char clamp against a raised ceiling. Unset env reproduces
    the production default exactly.
    """
    try:
        return max(500, int(os.environ.get("COGNITHOR_MAX_GOAL_CHARS",
                                          MAX_GOAL_CHARS)))
    except ValueError:
        return MAX_GOAL_CHARS
MAX_TOKENS_CAP = 131072
MAX_STORED_RUNS = 100

# Default instruction set for API runs: the JSON command protocol the runner
# parses. Callers may override it with their own system_prompt. Without one,
# the model had to infer the protocol from tab hints alone, and every model
# tested answered in its native tool-call dialect (XML/DSML) instead.
DEFAULT_RUN_PROMPT = (
    "You are an autonomous agent. You act by replying with JSON command "
    "objects - never XML tags or prose-only tool calls. Commands: "
    '{"command": "open_app", "app_id": "<app id>"} opens an app and returns '
    'its tab_id and interface; {"command": "execute", "app_id": "<app id>", '
    '"params": {<arguments as the interface describes>}} runs it; '
    '{"command": "close_tab", "tab_id": "<id>"} closes a tab; '
    '{"command": "hide_tab", "tab_id": "<id>"} hides a tab from your '
    'context without closing it (unhide_tab restores it) - the Context '
    'Window tab itemises per-tab usage so you can clean up the screen '
    'yourself. You may emit '
    'several JSON objects in one reply. Only objects with a "command" field '
    "are executed; anything else is ignored. After each reply you will see "
    "the results. Never repeat a command that already succeeded - its result "
    "stays visible in the tabs and past actions; read it and move on. When "
    "the goal is achieved, reply in plain text without JSON."
)

# Issue #342: an alarm wake run is a bounded *reaction*, not a new workload.
# Keep the turn/time/token budget small so a runaway model cannot park the
# single wake worker (or spend unbounded money) on one reminder.
# E6g sweep (2026-12-19): 3 turns bound every wake (5/5 used all 3, one never
# finished its read->write task); at 5 the model finished and stopped by
# itself in 3-5 turns (5/5 completed, output -53%). Raised to 5; the wall and
# token caps stay the runaway bounds.
ALARM_WAKE_MAX_TURNS = 5
# E6 wake arm (2026-12-18): a single slow provider call can exceed 60 s (beam
# 6h wake: `timeout`, 0 turns, 62 s), and the provider timeout alone is 120 s.
# 180 s = one full provider timeout + room for the remaining turns; the
# 3-turn cap stays the real bound. Env-overridable per server process.
ALARM_WAKE_MAX_SECONDS = 180.0
# E6 wake arm (2026-12-18): the old 4096 counted input+output, so on a
# long-lived agent the first command turn alone exceeded it and every wake
# ended `budget` after one turn although the policy allows three. Measured:
# 4096 -> budget, 1 turn, ~10.3k tokens used; 65536 -> completed, 2-3 turns,
# max 30.1k. Raised to a high ceiling (2x the measured need, room for
# 1M-context agents); the 3-turn and 60 s caps remain the real governing
# bounds, and both are env-overridable for future sweeps.
ALARM_WAKE_MAX_TOTAL_TOKENS = 131072


def alarm_wake_max_seconds() -> float:
    """Per-wake wall clock (E6 sweep: env-overridable per server process)."""
    try:
        return max(10.0, float(os.environ.get(
            "COGNITHOR_ALARM_WAKE_MAX_SECONDS", ALARM_WAKE_MAX_SECONDS)))
    except ValueError:
        return ALARM_WAKE_MAX_SECONDS


def alarm_wake_max_tokens() -> int:
    """Per-wake token budget (E6 sweep: env-overridable per server process).

    The budget counts input+output, so on a long-lived agent the first
    turn's input alone can exceed the 4096 default and the wake ends
    ``budget`` after one command turn even though the policy allows three.
    """
    try:
        return max(1024, int(os.environ.get(
            "COGNITHOR_ALARM_WAKE_MAX_TOKENS", ALARM_WAKE_MAX_TOTAL_TOKENS)))
    except ValueError:
        return ALARM_WAKE_MAX_TOTAL_TOKENS


def alarm_wake_max_turns() -> int:
    """Per-wake turn cap (E6g sweep: env-overridable per server process).

    The 3-turn default is the governing bound now that the token and wall
    caps are high ceilings: a wake that must read a file and then write a
    derived value can run out of turns before it finishes. The cap stays a
    high ceiling against runaways - the clamp keeps an outrageous env value
    bounded.
    """
    try:
        requested = int(os.environ.get(
            "COGNITHOR_ALARM_WAKE_MAX_TURNS", ALARM_WAKE_MAX_TURNS))
    except ValueError:
        return ALARM_WAKE_MAX_TURNS
    return min(20, max(1, requested))


def build_agent_runner(state) -> AgentRunner:
    """Build the production runner from already-initialized app state."""
    required = ("app_tab_mgr", "endpoint_mgr", "agent_mgr")
    missing = [name for name in required if getattr(state, name, None) is None]
    if missing:
        raise RuntimeError(
            "Agent runtime not initialized (missing: " + ", ".join(missing) + ")")
    return AgentRunner(
        app_tab_mgr=state.app_tab_mgr,
        endpoint_mgr=state.endpoint_mgr,
        agent_mgr=state.agent_mgr,
        past_actions_svc=getattr(state, "past_actions_svc", None),
        notes_manager=getattr(state, "notes_manager", None),
        diary_svc=getattr(state, "diary_svc", None),
        alarm_svc=getattr(state, "alarm_svc", None),
        agent_app_mgr=getattr(state, "agent_app_mgr", None),
        time_svc=getattr(state, "time_svc", None),
    )


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def provider_available(endpoint_mgr) -> bool:
    """Best-effort "is a provider configured" probe (issue #342).

    The real ``EndpointManager`` exposes a tracker; when it reports no active
    and no registered provider, an alarm wake must record a soft skip instead
    of calling ``chat`` (which would raise "No provider configured"). Custom
    gateways that cannot be introspected are given the benefit of the doubt —
    their own ``chat`` error is then handled by the worker's fail-soft path.
    """
    if endpoint_mgr is None:
        return False
    tracker = getattr(endpoint_mgr, "tracker", None)
    get_active = getattr(tracker, "get_active_provider", None)
    list_providers = getattr(tracker, "list_providers", None)
    if get_active is None or list_providers is None:
        return True
    try:
        if get_active() is not None:
            return True
        return bool(list_providers())
    except Exception:
        logger.exception("Failed to inspect configured providers")
        return False


def alarm_wake_goal(item) -> str:
    """The user/world event recorded for an alarm-triggered run."""
    return (
        f"Alarm {item.alarm_id} rang at {item.alarm_time}: "
        f"{item.message or '(no message)'}"
    )


def alarm_wake_prompt(item) -> str:
    """The ringing-alarm banner the wake run's model sees (issue #342).

    Built with the shared #076/#301 banner builder so the wake prompt has the
    same shape as a turn that observes a freshly fired alarm. It is prompt
    text only: the alarm row's triggered state and the tab-rendered banner
    semantics are untouched.

    The wake run passes this text as the *system* prompt, replacing
    ``DEFAULT_RUN_PROMPT``. Without that protocol block the model answered in
    its native tool-call dialect (XML ``<acknowledge_alarm .../>``) which the
    runner does not execute, so the reaction could not act and the alarm
    stayed ringing (E6 wake arm, 2026-12-18). Keep the block.
    """
    banner = build_alarm_notification(
        [{"id": item.alarm_id, "message": item.message}], [])
    return (
        DEFAULT_RUN_PROMPT
        + "\n"
        + banner
        + "\nA scheduled alarm just fired. Decide what to do about it now, "
          "act if needed, then acknowledge it."
    )


def run_alarm_wake(state, item) -> dict:
    """Execute one queued alarm wake through the shared production runner.

    Soft outcomes (paused/absent agent, no provider) return
    ``{"status": "skipped", "reason": ...}`` so the queue records why nothing
    ran. Real failures propagate; the wake worker logs and records them
    without touching the scheduler loop.
    """
    agent_mgr = getattr(state, "agent_mgr", None)
    if agent_mgr is None:
        return {"status": "skipped", "reason": "agent manager unavailable"}
    agent = agent_mgr.get_agent(item.agent_id)
    if agent is None:
        return {"status": "skipped", "reason": "agent not found"}
    if is_paused(agent):
        return {"status": "skipped", "reason": "agent paused"}
    endpoint_mgr = getattr(state, "endpoint_mgr", None)
    if not provider_available(endpoint_mgr):
        return {"status": "skipped", "reason": "no provider"}

    runner = build_agent_runner(state)
    goal = alarm_wake_goal(item)
    # A wake is a run like any other: without a record and events the agent
    # would act with nothing for the frontend to show.
    registry = getattr(state, "agent_run_registry", None)
    run = None
    extra = {}
    if registry is not None:
        event_log = event_log_for(state)
        try:
            run = registry.create(agent_id=item.agent_id, goal=goal, on_evict=event_log.discard)
        except RunCapacityError:
            logger.warning("Alarm wake for %s is unrecorded: too many active runs", item.agent_id)
    if run is not None:
        runner.event_sink = lambda rid, etype, data: event_log.append(
            rid, item.agent_id, etype, data)
        extra = {"run_id": run.run_id, "should_cancel": lambda: registry.is_cancelled(run.run_id)}
    try:
        runner.record_user_event(item.agent_id, goal)
        summary = runner.run_loop(
            item.agent_id,
            system_prompt=alarm_wake_prompt(item),
            max_turns=alarm_wake_max_turns(),
            max_seconds=alarm_wake_max_seconds(),
            max_total_tokens=alarm_wake_max_tokens(),
            **extra,
        )
    except Exception as exc:
        if run is not None:
            registry.finish(run.run_id, "failed", error=f"Agent run failed ({type(exc).__name__})")
            keep_run_events(registry, event_log, run)
        raise
    if run is not None:
        registry.finish(run.run_id, summary.get("status", "completed"), summary=summary)
        keep_run_events(registry, event_log, run)
    return summary


def compact_events(events: list[dict]) -> list[dict]:
    """Join neighbouring text deltas, keeping each chunk at most 2000 chars."""
    result: list[dict] = []
    for event in events:
        previous = result[-1] if result else None
        if (previous is not None and event["type"] == previous["type"]
                and event["type"] in ("reasoning_delta", "content_delta")):
            text = previous["data"].get("text", "") + event["data"].get("text", "")
            if len(text) <= 2000:
                result[-1] = {**event, "ts": previous["ts"], "data": {"text": text}}
                continue
        result.append(event)
    return result


def event_log_for(state) -> RunEventLog:
    """The one live run-event log of this app."""
    log = getattr(state, "agent_run_event_log", None)
    if log is None:
        log = state.agent_run_event_log = RunEventLog()
    return log


def keep_run_events(registry, event_log, run) -> None:
    events: list[dict] = []
    while True:
        batch = event_log.read(
            run.run_id, run.agent_id, events[-1]["seq"] if events else 0, 1000)
        events += batch
        if len(batch) < 1000:
            break
    registry.keep_events(run.run_id, events)


@dataclass
class AgentRun:
    run_id: str
    agent_id: str
    goal: str
    status: str = "running"
    cancel_requested: bool = False
    error: Optional[str] = None
    created_at: str = field(default_factory=_now)
    updated_at: str = field(default_factory=_now)
    summary: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        payload = {
            "run_id": self.run_id,
            "agent_id": self.agent_id,
            "goal": self.goal,
            "status": self.status,
            "cancel_requested": self.cancel_requested,
            "error": self.error,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }
        # The turn-loop summary (turn_count/final_response/turns/usage/...)
        # shares the run's terminal status, so it can be merged flat.
        for key, value in self.summary.items():
            if key != "status":
                payload[key] = value
        return payload


class RunCapacityError(Exception):
    """All registry slots are occupied by active runs."""


# Q09 improvement: the registry is in-memory, so a SIGKILL used to make the
# in-flight run vanish (GET 404, no row, no error marker). The store keeps one
# durable row per API run in the API database; on startup any row still
# "running" is marked "interrupted" with an explicit error. Deliberately no
# at-least-once *recovery*: re-running a goal whose side effects are unknown
# could duplicate writes, so the record is the improvement, not a replay.
RUN_RECORD_INTERRUPTED = (
    "Server restarted while the run was in flight - the run was not resumed "
    "(ordinary runs have no at-least-once recovery)."
)
MAX_STORED_RUN_RECORDS = 500


class RunRecordStore:
    """Durable run records (``api_runs``) backing the in-process registry."""

    TABLE = "api_runs"
    EVENTS_TABLE = "api_run_events"

    def __init__(self, svc, max_records: int = MAX_STORED_RUN_RECORDS):
        self._svc = svc
        self._max_records = max(1, int(max_records))
        self._svc.execute_script_once(self.TABLE, f"""
            CREATE TABLE IF NOT EXISTS {self.TABLE} (
                run_id           TEXT PRIMARY KEY,
                agent_id         TEXT NOT NULL,
                goal             TEXT,
                status           TEXT NOT NULL DEFAULT 'running',
                cancel_requested INTEGER NOT NULL DEFAULT 0,
                error            TEXT,
                summary          TEXT,
                created_at       TEXT,
                updated_at       TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_{self.TABLE}_agent
                ON {self.TABLE}(agent_id);
            CREATE INDEX IF NOT EXISTS idx_{self.TABLE}_created
                ON {self.TABLE}(created_at);
        """)
        self._svc.execute_script_once(self.EVENTS_TABLE, f"""
            CREATE TABLE IF NOT EXISTS {self.EVENTS_TABLE} (
                run_id TEXT PRIMARY KEY,
                events TEXT NOT NULL
            );
        """)

    @staticmethod
    def _row_to_run(row) -> Optional["AgentRun"]:
        if row is None:
            return None
        try:
            summary = json.loads(row["summary"]) if row["summary"] else {}
        except (TypeError, ValueError):
            summary = {}
        return AgentRun(
            run_id=row["run_id"],
            agent_id=row["agent_id"],
            goal=row["goal"] or "",
            status=row["status"],
            cancel_requested=bool(row["cancel_requested"]),
            error=row["error"],
            created_at=row["created_at"] or "",
            updated_at=row["updated_at"] or "",
            summary=summary if isinstance(summary, dict) else {},
        )

    def save(self, run: "AgentRun") -> None:
        self._svc.execute(
            f"INSERT OR REPLACE INTO {self.TABLE} "
            "(run_id, agent_id, goal, status, cancel_requested, error, summary, "
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (run.run_id, run.agent_id, run.goal, run.status,
             int(run.cancel_requested), run.error, json.dumps(run.summary or {}),
             run.created_at, run.updated_at),
        )

    def get(self, run_id: str, agent_id: Optional[str] = None) -> Optional["AgentRun"]:
        run = self._row_to_run(self._svc.query_one(
            f"SELECT * FROM {self.TABLE} WHERE run_id = ?", (run_id,)))
        if run is None or (agent_id is not None and run.agent_id != agent_id):
            return None
        return run

    def latest(self, agent_id: str) -> Optional["AgentRun"]:
        return self._row_to_run(self._svc.query_one(
            f"SELECT * FROM {self.TABLE} WHERE agent_id = ? "
            "ORDER BY created_at DESC, rowid DESC LIMIT 1", (agent_id,)))

    def history(self, agent_id: str, limit: int) -> list["AgentRun"]:
        rows = self._svc.query(
            f"SELECT * FROM {self.TABLE} WHERE agent_id = ? "
            "ORDER BY created_at DESC, rowid DESC LIMIT ?", (agent_id, limit))
        return [self._row_to_run(row) for row in rows]

    def save_events(self, run_id: str, events: list[dict]) -> None:
        self._svc.execute(
            f"INSERT OR REPLACE INTO {self.EVENTS_TABLE} (run_id, events) VALUES (?, ?)",
            (run_id, json.dumps(events)))

    def events(self, run_id: str) -> list[dict]:
        row = self._svc.query_one(
            f"SELECT events FROM {self.EVENTS_TABLE} WHERE run_id = ?", (run_id,))
        try:
            return json.loads(row["events"]) if row is not None else []
        except (TypeError, ValueError):
            return []

    def mark_interrupted(self) -> int:
        """Mark every run left ``running`` by a dead process as interrupted.

        Called once at startup, before the registry accepts new runs. Returns
        the number of rows updated. Also prunes the oldest rows beyond
        ``max_records`` so the table stays bounded across restarts.
        """
        cursor = self._svc.execute(
            f"UPDATE {self.TABLE} SET status = 'interrupted', error = ?, "
            "updated_at = ? WHERE status = 'running'",
            (RUN_RECORD_INTERRUPTED, _now()),
        )
        self._svc.execute(
            f"DELETE FROM {self.TABLE} WHERE run_id NOT IN ("
            f"SELECT run_id FROM {self.TABLE} "
            "ORDER BY created_at DESC, rowid DESC LIMIT ?)",
            (self._max_records,),
        )
        self._svc.execute(
            f"DELETE FROM {self.EVENTS_TABLE} WHERE run_id NOT IN "
            f"(SELECT run_id FROM {self.TABLE})")
        return int(cursor.rowcount or 0)


class AgentRunRegistry:
    """Bounded in-process run records (results are also in ``agent_runs``).

    ``store`` is an optional :class:`RunRecordStore`: when given, every
    lifecycle change is mirrored to the API database and lookups fall back to
    it, so a run interrupted by a crash/restart is still visible as
    ``interrupted`` instead of 404.
    """

    def __init__(self, max_runs: int = MAX_STORED_RUNS, store: Optional[RunRecordStore] = None):
        self._max_runs = max(1, int(max_runs))
        self._runs: "OrderedDict[str, AgentRun]" = OrderedDict()
        self._lock = threading.Lock()
        self._store = store

    def _persist(self, run: AgentRun) -> None:
        if self._store is None:
            return
        try:
            self._store.save(run)
        except Exception:  # durability must never abort the run itself
            logger.exception("Failed to persist run record %s", run.run_id)

    def history(self, agent_id: str, limit: int = 50) -> list[AgentRun]:
        """Newest first, from memory and the durable store."""
        with self._lock:
            runs = {r.run_id: r for r in self._runs.values() if r.agent_id == agent_id}
        if self._store is not None:
            for run in self._store.history(agent_id, limit):
                runs.setdefault(run.run_id, run)
        return sorted(runs.values(), key=lambda r: r.created_at, reverse=True)[:limit]

    def keep_events(self, run_id: str, events: list[dict]) -> None:
        """Store a finished run's events so they outlive this process."""
        if self._store is None or not events:
            return
        try:
            self._store.save_events(run_id, compact_events(events))
        except Exception:  # durability must never abort the run itself
            logger.exception("Failed to persist events of run %s", run_id)

    def kept_events(self, run_id: str) -> list[dict]:
        return [] if self._store is None else self._store.events(run_id)

    def create(self, agent_id: str, goal: str, *, on_evict=None) -> AgentRun:
        run = AgentRun(
            run_id=secrets.token_hex(12),
            agent_id=agent_id,
            goal=goal,
        )
        with self._lock:
            if len(self._runs) >= self._max_runs:
                finished_id = next(
                    (key for key, value in self._runs.items() if value.status != "running"),
                    None,
                )
                if finished_id is None:
                    raise RunCapacityError("Too many active runs")
                del self._runs[finished_id]
                if on_evict is not None:
                    on_evict(finished_id)
            self._runs[run.run_id] = run
        self._persist(run)
        return run

    def latest(self, agent_id: str) -> Optional[AgentRun]:
        with self._lock:
            matches = [run for run in reversed(self._runs.values()) if run.agent_id == agent_id]
            found = next((run for run in matches if run.status == "running"),
                         matches[0] if matches else None)
        if found is not None:
            return found
        if self._store is not None:
            try:
                return self._store.latest(agent_id)
            except Exception:
                logger.exception("Failed to read the latest persisted run")
        return None

    def get(self, run_id: str, agent_id: Optional[str] = None) -> Optional[AgentRun]:
        with self._lock:
            run = self._runs.get(run_id)
        if run is None:
            # Q09: after a restart the in-process record is gone; the durable
            # row is the only trace of the interrupted run.
            if self._store is not None:
                try:
                    return self._store.get(run_id, agent_id=agent_id)
                except Exception:
                    logger.exception("Failed to read persisted run %s", run_id)
            return None
        if agent_id is not None and run.agent_id != agent_id:
            return None
        return run

    def finish(
        self,
        run_id: str,
        status: str,
        summary: Optional[dict] = None,
        error: Optional[str] = None,
    ) -> Optional[AgentRun]:
        with self._lock:
            run = self._runs.get(run_id)
            if run is None:
                return None
            run.status = status
            run.summary = summary or {}
            run.error = error
            run.updated_at = _now()
        self._persist(run)
        return run

    def request_cancel(self, run_id: str, agent_id: Optional[str] = None) -> Optional[AgentRun]:
        with self._lock:
            run = self._runs.get(run_id)
            if run is None or (agent_id is not None and run.agent_id != agent_id):
                return None
            if run.status == "running":
                run.cancel_requested = True
                run.updated_at = _now()
        self._persist(run)
        return run

    def is_cancelled(self, run_id: str) -> bool:
        with self._lock:
            run = self._runs.get(run_id)
            return bool(run and run.cancel_requested)
