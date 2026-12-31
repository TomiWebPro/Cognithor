"""Versioned run-event log for live agent observation (issue #355).

The frontend cannot observe an agent while it is inferring or executing: the
provider call is buffered and ``AgentRunner.run()`` is synchronous. This
module is the backend half of the live lane:

* :data:`EVENT_TYPES` — the versioned schema (``v`` field). Sequence IDs are
  monotonically increasing per log; consumers reconnect with ``after_seq``.
  No chain-of-thought is fabricated: only provider-exposed, buffered facts
  are emitted (run/turn/inference/tool/error markers).
* :class:`RunEventLog` — bounded, thread-safe, in-process per-run buffers.
  Secrets are redacted before storage so the stream can be exposed to the UI
  layer without leaking credentials.

Transport lives in ``api_service/routers/agents_router.py``
(``GET /agents/{id}/runs/{run_id}/events`` as SSE with replay). The runner
emits through an optional ``event_sink`` callable so simulator/offline use
stays silent.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from copy import deepcopy
from itertools import islice
from typing import Optional

EVENT_SCHEMA_VERSION = 1

EVENT_TYPES = frozenset({
    "run_started",
    "turn_started",
    "inference_started",
    "reasoning_delta",
    "content_delta",
    "inference_finished",
    "tool_finished",
    "turn_ended",
    "run_ended",
    "cancelled",
    "error",
})

MAX_EVENTS_PER_RUN = 4000

# Keys stripped from event data before storage (issue #355: secret redaction).
_SECRET_KEYS = frozenset({
    "password", "token", "secret", "api_key", "apikey", "access_token",
    "refresh_token", "authorization", "db_key", "private_key", "seed",
})


def redact_event_data(data) -> dict:
    """Return a JSON-safe copy of ``data`` with secret values masked."""
    if not isinstance(data, dict):
        return {"value": "[non-dict payload redacted]"}
    def clean_value(value, depth=0):
        if depth > 32:
            return "[nesting limit reached]"
        if isinstance(value, dict):
            return {
                str(key): "[redacted]" if str(key).lower() in _SECRET_KEYS
                else clean_value(item, depth + 1)
                for key, item in value.items()
            }
        if isinstance(value, (list, tuple)):
            return [clean_value(item, depth + 1) for item in value]
        if isinstance(value, str):
            return value if len(value) <= 2000 else value[:2000] + f"... ({len(value)} chars)"
        if value is None or isinstance(value, (bool, int)):
            return value
        if isinstance(value, float) and math.isfinite(value):
            return value
        return "[unsupported value redacted]"

    return clean_value(data)


class RunEventLog:
    """Bounded per-run event buffers with global sequence ids."""

    def __init__(self, max_events_per_run: int = MAX_EVENTS_PER_RUN):
        self._max = max(1, int(max_events_per_run))
        self._lock = threading.Lock()
        self._seq = 0
        self._buffers: dict[str, deque[dict]] = {}

    def append(
        self,
        run_id: str,
        agent_id: str,
        event_type: str,
        data: Optional[dict] = None,
    ) -> dict:
        """Store one event and return an independent snapshot with its sequence ID."""
        if event_type not in EVENT_TYPES:
            raise ValueError(f"Unknown run event type: {event_type!r}")
        payload = redact_event_data(data or {})
        with self._lock:
            self._seq += 1
            record = {
                "v": EVENT_SCHEMA_VERSION,
                "seq": self._seq,
                "ts": time.time(),
                "run_id": run_id,
                "agent_id": agent_id,
                "type": event_type,
                "data": payload,
            }
            buf = self._buffers.get(run_id)
            if buf is None:
                buf = deque(maxlen=self._max)
                self._buffers[run_id] = buf
            buf.append(record)
        return deepcopy(record)

    def read(
        self,
        run_id: str,
        agent_id: str,
        after_seq: int = 0,
        limit: int = 200,
    ) -> list[dict]:
        """Replay independent snapshots for ``run_id`` after ``after_seq``.

        Cross-agent reads return [] (same 404 contract as the run record
        itself is enforced by the route); the log only filters by run.
        """
        limit = max(1, min(int(limit), 1000))
        with self._lock:
            matching_events = (
                e for e in self._buffers.get(run_id, ())
                if e["seq"] > after_seq and e["agent_id"] == agent_id
            )
            events = list(islice(matching_events, limit))
        return deepcopy(events)

    def discard(self, run_id: str) -> None:
        with self._lock:
            self._buffers.pop(run_id, None)

    def latest_seq(self, run_id: str) -> int:
        with self._lock:
            buf = self._buffers.get(run_id)
            return buf[-1]["seq"] if buf else 0
