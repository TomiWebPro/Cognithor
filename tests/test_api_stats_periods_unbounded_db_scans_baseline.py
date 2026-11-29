"""Arbitrary ``periods`` triggers one synchronous full aggregate per token (#304).

All four ``/stats/*`` handlers (``api_service/routers/stats_router.py:17-69``)
split a raw ``periods`` string with no length cap, count cap, dedupe or
allowlist, then call the tracker directly from an ``async def`` route.  Each
period becomes one blocking SQLite aggregate (``endpoint/database.py:608-617``,
``:709-718``, ``:743-768``); any unrecognised token (including ``"all"``) maps
to ``None`` in ``_period_to_hours`` (``:591-606``), which builds a query with
no ``WHERE`` clause — a full-table scan — and the response grows one key per
period.

Observation smokes: the real async routes are driven with recording stand-ins
to watch the uncapped list reach the tracker, and the real ``Tracker`` is
driven with a recording DB to watch one aggregate query per period, the
WHERE-less unknown-token query, and the absence of any thread offload.  The
current behavior is pinned as a KNOWN BASELINE so capping / validation /
threadpool offload flips these assertions; controls prove the default list and
the period→hours mapping already exist upstream of the missing guard.
"""

from __future__ import annotations

import asyncio
import inspect

import pytest

from api_service.routers import stats_router
from endpoint.database import Tracker

ROUTES = (
    stats_router.get_token_usage,
    stats_router.get_token_usage_by_agent,
    stats_router.get_timing,
    stats_router.get_timing_by_agent,
)


class _NullLog:
    def error(self, *args, **kwargs):
        pass

    def info(self, *args, **kwargs):
        pass

    def warning(self, *args, **kwargs):
        pass

    def notify(self, *args, **kwargs):
        pass


class _RecordingSvc:
    """Records the SQL the real Tracker builds; no real DB, no network."""

    use_encryption = False

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, tuple, bool]] = []

    def _on_loop(self) -> bool:
        try:
            asyncio.get_running_loop()
            return True
        except RuntimeError:
            return False

    def execute_script(self, sql: str) -> None:
        pass

    def execute(self, sql: str, params=None) -> None:
        pass

    def query_one(self, sql: str, params=None):
        on_loop = self._on_loop()
        if "schema_version" in sql:
            kind = "schema"
        elif "agent_runs" in sql:
            kind = "agent_runs"
        else:
            kind = "usage_log"
        self.calls.append((kind, sql, tuple(params or ()), on_loop))
        if kind == "schema":
            return None
        if kind == "agent_runs":
            return (0.0, 0.0, 0.0, 0.0, 0)
        return (0, 0, 0.0, 0)

    def query(self, sql: str, params=None):
        on_loop = self._on_loop()
        if "DISTINCT agent_id" in sql:
            kind = "agent_runs:agents" if "agent_runs" in sql else "usage_log:agents"
            self.calls.append((kind, sql, (), on_loop))
            return [("agent-a",), ("agent-b",)]
        self.calls.append(("names", sql, (), on_loop))
        return []


class _RecordingTracker:
    def __init__(self) -> None:
        self.calls: list[tuple[str, list[str]]] = []

    def _record(self, name: str, periods) -> dict:
        as_list = list(periods)
        self.calls.append((name, as_list))
        return {p: {} for p in as_list}

    def get_token_usage_by_period(self, periods, agent_id=None):
        return self._record("tokens", periods)

    def get_token_usage_by_agent_periods(self, periods):
        return self._record("tokens_by_agent", periods)

    def get_timing_by_period(self, periods, agent_id=None):
        return self._record("timing", periods)

    def get_timing_by_agent_periods(self, periods):
        return self._record("timing_by_agent", periods)

    def _period_to_hours(self, p):
        return None

    def get_idle_breakdown(self, period_hours=None, agent_id=None):
        return {}


class _Mgr:
    def __init__(self, tracker) -> None:
        self.tracker = tracker


def _call(route, periods, tracker):
    return asyncio.run(
        route(request=None, periods=periods, endpoint_mgr=_Mgr(tracker))
    )


def test_routes_split_thousands_of_repeated_periods_without_cap_or_dedupe() -> None:
    """KNOWN BASELINE (#304): 2000 identical tokens reach the tracker intact."""
    periods = ",".join(["all"] * 2000)
    for route in ROUTES:
        tracker = _RecordingTracker()
        response = _call(route, periods, tracker)
        name, passed = tracker.calls[0]
        assert len(passed) == 2000  # no count/char cap, no dedupe
        assert set(passed) == {"all"}
        key = "periods" if name in ("tokens", "timing") else "agents"
        # Only the response *dict* collapses the duplicates; the tracker still
        # ran 2000 aggregates. Distinct tokens grow the body one key each.
        assert len(response[key]) == 1
        distinct = ",".join(f"p{i}" for i in range(200))
        fresh = _RecordingTracker()
        distinct_resp = _call(route, distinct, fresh)
        assert len(fresh.calls[0][1]) == 200
        assert len(distinct_resp[key]) == 200


def test_empty_periods_still_uses_the_six_item_default() -> None:
    """Control (#304): the allowlist default exists — it is just not enforced."""
    for route in ROUTES:
        tracker = _RecordingTracker()
        _call(route, "", tracker)
        assert tracker.calls[0][1] == stats_router.DEFAULT_PERIODS


def test_routes_are_async_yet_call_the_tracker_on_the_event_loop() -> None:
    """KNOWN BASELINE (#304): no run_in_threadpool / to_thread offload exists."""
    for route in ROUTES:
        assert inspect.iscoroutinefunction(route)
        src = inspect.getsource(route)
        assert "run_in_threadpool" not in src
        assert "to_thread" not in src

    svc = _RecordingSvc()
    tracker = Tracker(svc=svc, log_service=_NullLog())
    svc.calls.clear()
    _call(stats_router.get_token_usage, "all,all", tracker)
    aggregates = [c for c in svc.calls if c[0] == "usage_log"]
    assert len(aggregates) == 2
    assert all(c[3] is True for c in aggregates)  # ran inside the event loop


def test_unknown_period_becomes_a_where_less_full_scan() -> None:
    """KNOWN BASELINE (#304): "bogus" maps to None → no WHERE, empty params."""
    svc = _RecordingSvc()
    tracker = Tracker(svc=svc, log_service=_NullLog())
    svc.calls.clear()
    tracker.get_token_usage_by_period(["bogus"])
    called = [c for c in svc.calls if c[0] == "usage_log"]
    assert len(called) == 1
    assert "WHERE" not in called[0][1]
    assert called[0][2] == ()

    svc.calls.clear()
    tracker.get_token_usage_by_period(["1h"])
    bounded = [c for c in svc.calls if c[0] == "usage_log"]
    assert "WHERE timestamp >=" in bounded[0][1]
    assert bounded[0][2] == ("-1.0 hours",)


def test_each_period_adds_one_synchronous_aggregate_query() -> None:
    """KNOWN BASELINE (#304): N periods = N aggregates, on token and timing."""
    periods = ["all"] * 40
    svc = _RecordingSvc()
    tracker = Tracker(svc=svc, log_service=_NullLog())

    svc.calls.clear()
    tracker.get_token_usage_by_period(periods, agent_id="agent-a")
    token_queries = [c for c in svc.calls if c[0] == "usage_log"]
    assert len(token_queries) == 40

    svc.calls.clear()
    tracker.get_timing_by_period(periods)
    timing_queries = [c for c in svc.calls if c[0] == "agent_runs"]
    assert len(timing_queries) == 40
    assert all(c[1].startswith("SELECT") for c in timing_queries)


def test_control_period_to_hours_mapping_already_exists() -> None:
    """Control (#304): the parser is present; only the validation is missing."""
    assert Tracker._period_to_hours("all") is None
    assert Tracker._period_to_hours("1h") == 1.0
    assert Tracker._period_to_hours("7d") == 168.0
    assert Tracker._period_to_hours("bogus") is None
