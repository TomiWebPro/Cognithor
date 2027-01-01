"""REST diary writes use the agent's simulated clock (#319).

The agent-facing writers pass the shared clock to ``append_diary``, and the
REST route now does too. Without a clock ``DiaryService._today`` still falls
back to real UTC; because ``(agent_id, date)`` is UNIQUE, a writer that forgot
``time_svc`` would split one agent into two diaries. The file keeps its
original name.

Observation smokes: drive ``DiaryService.append_diary`` both ways and READ the
two date keys, then probe the REST route source. No timestamps, tab ids or
wording snapshots beyond the date keys themselves.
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


def test_write_without_a_clock_uses_wall_clock():
    """#319: why the route must pass time_svc: without it the date differs."""
    with tempfile.TemporaryDirectory() as tmp:
        diary_svc, time_svc = _services(Path(tmp))
        aid = "agent-319"
        rest = diary_svc.append_diary(aid, "via-rest")            # no clock passed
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


def test_rest_route_passes_the_shared_clock():
    """#319: the REST writer uses the same clock as both dispatch paths."""
    src = ROUTER.read_text(encoding="utf-8")
    assert "diary_svc.append_diary(agent_id, content, time_svc=time_svc)" in src
    assert "record_world_mutation(" in src  # #320: and leaves a cause row
    assert "time_svc=self.time_svc" in RUNNER.read_text(encoding="utf-8")
    assert "time_svc=time_svc" in SIM.read_text(encoding="utf-8")
