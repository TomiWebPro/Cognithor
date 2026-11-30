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

import secrets
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from core.agent.runner import AgentRunner

DEFAULT_MAX_TURNS = 6
MAX_TURNS_CAP = 12
DEFAULT_TIMEOUT_SECONDS = 120.0
MAX_TIMEOUT_SECONDS = 300.0
MAX_GOAL_CHARS = 4000
MAX_SYSTEM_PROMPT_CHARS = 2000
MAX_TOKENS_CAP = 8192
MAX_STORED_RUNS = 100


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


class AgentRunRegistry:
    """Bounded in-process run records (results are also in ``agent_runs``)."""

    def __init__(self, max_runs: int = MAX_STORED_RUNS):
        self._max_runs = max(1, int(max_runs))
        self._runs: "OrderedDict[str, AgentRun]" = OrderedDict()
        self._lock = threading.Lock()

    def create(self, agent_id: str, goal: str) -> AgentRun:
        run = AgentRun(
            run_id=secrets.token_hex(12),
            agent_id=agent_id,
            goal=goal,
        )
        with self._lock:
            self._runs[run.run_id] = run
            while len(self._runs) > self._max_runs:
                self._runs.popitem(last=False)
        return run

    def get(self, run_id: str, agent_id: Optional[str] = None) -> Optional[AgentRun]:
        with self._lock:
            run = self._runs.get(run_id)
        if run is None:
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
            return run

    def request_cancel(self, run_id: str, agent_id: Optional[str] = None) -> Optional[AgentRun]:
        with self._lock:
            run = self._runs.get(run_id)
            if run is None or (agent_id is not None and run.agent_id != agent_id):
                return None
            if run.status == "running":
                run.cancel_requested = True
                run.updated_at = _now()
            return run

    def is_cancelled(self, run_id: str) -> bool:
        with self._lock:
            run = self._runs.get(run_id)
            return bool(run and run.cancel_requested)
