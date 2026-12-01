from __future__ import annotations

import datetime
import math
from dataclasses import dataclass
from typing import Optional

from secure_db_service import SecureDbService


def _utcnow() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


_DEFAULT_REAL_EPOCH = "1970-01-01T00:00:00+00:00"
_DEFAULT_AGENT_EPOCH = "1970-01-01T00:00:00+00:00"
_DEFAULT_RATIO = 1.0

# Issues #303/#505: bounds for the simulated clock. Non-finite or huge ratios
# make now() raise (OverflowError/ValueError), and extreme epochs push the
# agent clock out of datetime range — both persist and brick every turn.
_MAX_RATIO = 1e6
_EPOCH_MIN = datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc)
_EPOCH_MAX = datetime.datetime(2100, 1, 1, tzinfo=datetime.timezone.utc)


def _validate_epoch(value: str) -> datetime.datetime:
    """Parse and range-check an epoch string (issue #505).

    Naive datetimes are assumed UTC (matching the alarm layer's coercion)
    so the stored clock is never ambiguous.
    """
    dt = datetime.datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    if dt < _EPOCH_MIN or dt > _EPOCH_MAX:
        raise ValueError("Epoch out of range (1970-01-01 to 2100-01-01 UTC)")
    return dt


@dataclass
class TimeConfig:
    real_epoch: str = _DEFAULT_REAL_EPOCH
    agent_epoch: str = _DEFAULT_AGENT_EPOCH
    ratio: float = _DEFAULT_RATIO


class TimeService:
    """Configurable time progression service with epoch mapping.

    Maps a real-world datetime (real_epoch) to an agent datetime
    (agent_epoch) with a configurable ratio.

    Example:
        real_epoch  = 1999-05-21 00:00:00 UTC
        agent_epoch = 2024-06-15 00:00:00 UTC
        ratio       = 3.0  (1 real second = 3 agent seconds)

        Querying now() at 2026-06-02 12:00:00 UTC would return:
          - elapsed real seconds from real_epoch
          - scaled by 3.0 ratio
          - added to agent_epoch

    Default: 1970-01-01 → 1970-01-01, ratio 1:1
    """

    def __init__(self, svc: SecureDbService):
        self._svc = svc
        self._init_db()
        self._load_config()
        # Issue #334: in-memory record of the last successful set_config call
        # (applied values only). REST + both set_time commands all funnel
        # through set_config, so this one write covers every clock mutation
        # and the __time__ tab can render the cause. Never persisted: the
        # values themselves live in time_config; this is only the "what
        # changed last" line. Starts empty — no change has happened yet.
        self.last_change: Optional[dict] = None

    def _init_db(self) -> None:
        self._svc.execute_script_once('time', """
            CREATE TABLE IF NOT EXISTS time_config (
                key   TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
        """)

    def _get_cfg(self, key: str, default: str) -> str:
        row = self._svc.query_one(
            "SELECT value FROM time_config WHERE key = ?", (key,)
        )
        return row["value"] if row else default

    def _set_cfg(self, key: str, value: str) -> None:
        self._svc.execute(
            "INSERT OR REPLACE INTO time_config (key, value) VALUES (?, ?)",
            (key, value),
        )

    def _load_config(self) -> None:
        # Issues #303/#505: a poisoned row must not brick the service across
        # restarts — fall back to defaults for any corrupt value.
        try:
            real = _validate_epoch(
                self._get_cfg("real_epoch", _DEFAULT_REAL_EPOCH)
            )
        except (ValueError, TypeError):
            real = datetime.datetime.fromisoformat(_DEFAULT_REAL_EPOCH)
        try:
            agent = _validate_epoch(
                self._get_cfg("agent_epoch", _DEFAULT_AGENT_EPOCH)
            )
        except (ValueError, TypeError):
            agent = datetime.datetime.fromisoformat(_DEFAULT_AGENT_EPOCH)
        try:
            ratio = float(self._get_cfg("ratio", str(_DEFAULT_RATIO)))
            if not math.isfinite(ratio) or ratio <= 0 or ratio > _MAX_RATIO:
                raise ValueError("bad ratio")
        except (ValueError, TypeError):
            ratio = _DEFAULT_RATIO
        self._real_epoch = real
        self._agent_epoch = agent
        self._ratio = ratio

    def get_config(self) -> TimeConfig:
        return TimeConfig(
            real_epoch=self._real_epoch.isoformat(),
            agent_epoch=self._agent_epoch.isoformat(),
            ratio=self._ratio,
        )

    def set_config(
        self,
        real_epoch: Optional[str] = None,
        agent_epoch: Optional[str] = None,
        ratio: Optional[float] = None,
    ) -> TimeConfig:
        # Issues #303/#505: parse and validate ALL fields into locals first,
        # then apply atomically — no partial write on a later ValueError.
        new_real = self._real_epoch
        new_agent = self._agent_epoch
        new_ratio = self._ratio
        if real_epoch is not None:
            new_real = _validate_epoch(real_epoch)
        if agent_epoch is not None:
            new_agent = _validate_epoch(agent_epoch)
        if ratio is not None:
            if not isinstance(ratio, (int, float)):
                raise ValueError("Ratio must be a number")
            if not math.isfinite(ratio) or ratio <= 0 or ratio > _MAX_RATIO:
                raise ValueError("Ratio must be finite and positive (<= 1e6)")
            new_ratio = float(ratio)
        # Bound the product too: even individually valid fields can combine
        # into a clock now() cannot represent.
        try:
            elapsed = (_utcnow() - new_real).total_seconds()
            probe = new_agent + datetime.timedelta(seconds=elapsed * new_ratio)
            probe.timestamp()
        except (OverflowError, ValueError, OSError) as e:
            raise ValueError(f"Time config out of representable range: {e}")
        self._real_epoch = new_real
        self._agent_epoch = new_agent
        self._ratio = new_ratio
        self._set_cfg("real_epoch", self._real_epoch.isoformat())
        self._set_cfg("agent_epoch", self._agent_epoch.isoformat())
        self._set_cfg("ratio", str(self._ratio))
        # Issue #334: record the applied values for the __time__ tab's
        # Last change line (covers REST + both set_time commands).
        self.last_change = {
            "real_epoch": self._real_epoch.isoformat(),
            "agent_epoch": self._agent_epoch.isoformat(),
            "ratio": self._ratio,
        }

        return self.get_config()

    def get_last_change(self) -> Optional[dict]:
        """The applied values of the last successful set_config, if any."""
        return dict(self.last_change) if self.last_change is not None else None

    def set_ratio(self, ratio: float) -> None:
        self.set_config(ratio=ratio)

    def get_ratio(self) -> float:
        return self._ratio

    def now(self) -> datetime.datetime:
        elapsed = (_utcnow() - self._real_epoch).total_seconds()
        agent_offset = elapsed * self._ratio
        return self._agent_epoch + datetime.timedelta(seconds=agent_offset)

    def now_timestamp(self) -> float:
        return self.now().timestamp()
