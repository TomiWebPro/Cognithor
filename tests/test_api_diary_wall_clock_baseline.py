"""REST diary writes stamp real-UTC date, ignoring the agent's simulated clock (#319).

The agent-facing writers pass the shared clock: ``core/agent/runner.py:569-571``
and ``sim_agent_service/simulator.py:900`` both call
``append_diary(..., time_svc=<agent clock>)``. The REST route does not:
``api_service/routers/diary_router.py:35`` calls
``diary_svc.append_diary(agent_id, content)`` with no ``time_svc``, and
``DiaryService._today`` falls back to ``datetime.now(timezone.utc)``
(``core/diary/diary_service.py:54-57``). Because ``(agent_id, date)`` is UNIQUE,
an agent epoch shifted to 2099 yields two disjoint diaries for one agent:
the REST entry cannot be seen by any simulator command.

Observation smokes: drive ``DiaryService.append_diary`` both ways and READ the
two date keys and their entries, then probe the REST route source for the
missing ``time_svc``. Pinned as a KNOWN BASELINE so wiring
``request.app.state.time_svc`` into the route flips it. No timestamps, tab ids
or wording snapshots beyond the date keys themselves.
"""

from __future__ import annotations

import datetime
import tempfile
from pathlib import Path

import pytest

from app_check import ROOT  # puts ROOT on sys.path

ROUTER = ROOT / "api_service" / "routers" / "diary_router.py"
RUNNER = ROOT / "core" / "agent" / "runner.py"
SIM = ROOT / "sim_agent_service" / "simulator.py"
AGENT_DATE = "2099-01-02"


def _services(tmp: Path):
    """Build a DiaryService plus a TimeService shifted to a 2099 agent epoch."""
    from core import DiaryService, TimeService
    from secure_db_service import SecureDbService

    diary_svc = DiaryService(
        SecureDbService(tmp / "diary.db", use_encryption=False)
    )
    time_svc = TimeService(
        SecureDbService(tmp / "time.db", use_encryption=False)
    )
    real_now = datetime.datetime.now(datetime.timezone.utc)
    time_svc.set_config(
        real_epoch=real_now.isoformat(),
        agent_epoch=f"{AGENT_DATE}T12:00:00+00:00",
        ratio=1.0,
    )
    return diary_svc, time_svc


def test_rest_style_write_uses_wall_clock_known_baseline():
    """KNOWN BASELINE (#319): a no-time_svc write lands on the real-UTC day."""
    with tempfile.TemporaryDirectory() as tmp:
        diary_svc, time_svc = _services(Path(tmp))
        aid = "agent-319"
        rest = diary_svc.append_diary(aid, "via-rest")            # REST route path
        agent = diary_svc.append_diary(aid, "via-dispatch", time_svc=time_svc)

        real_today = datetime.datetime.now(datetime.timezone.utc).strftime(
            "%Y-%m-%d"
        )
        assert rest["date"] == real_today
        assert agent["date"] == AGENT_DATE
        assert rest["date"] != agent["date"]
        # Two disjoint memories for one agent (UNIQUE(agent_id, date)).
        assert diary_svc.get_entry(aid, real_today).content == "via-rest"
        assert diary_svc.get_entry(aid, AGENT_DATE).content == "via-dispatch"


def test_rest_route_omits_time_svc_known_baseline():
    """KNOWN BASELINE (#319): only the REST writer opts out of the shared clock."""
    src = ROUTER.read_text(encoding="utf-8")
    assert "result = diary_svc.append_diary(agent_id, content)" in src
    assert "_get_time_svc" not in src
    assert "time_svc" not in src
    # Contrast: both agent-facing dispatch paths DO supply the clock.
    assert "time_svc=self.time_svc" in RUNNER.read_text(encoding="utf-8")
    assert "time_svc=time_svc" in SIM.read_text(encoding="utf-8")
