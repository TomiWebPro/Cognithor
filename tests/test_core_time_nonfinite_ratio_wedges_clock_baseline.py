"""PUT /time/config accepts a non-finite ratio and wedges every agent clock (#303).

``set_time_config`` (``api_service/routers/time_router.py:42-49``) coerces
``ratio`` with bare ``float()`` and hands it to ``TimeService.set_config``,
whose only guard is ``ratio <= 0`` (``core/time/time_service.py:98-102``).
``inf``, ``nan`` and huge finite values all satisfy ``> 0`` (``nan <= 0`` is
``False``), so one authenticated request persists the value through
``_set_cfg`` and ``_load_config`` (``:64-77``) reloads it with plain ``float()``
on every restart.  ``now()`` (``:112-115``) then builds a
``datetime.timedelta`` from ``elapsed * ratio`` and raises before any
``__time__`` / ``__diary__`` tab can be rendered.

Observation smokes: drive the real async route with a real ``TimeService``
backed by a tiny recording DB and watch the stored row plus ``now()``.  The
current behavior is pinned as a KNOWN BASELINE so adding the finiteness /
magnitude guard flips these assertions; controls prove the existing
``ratio <= 0`` rejection (and the normal positive path) still hold.
"""

from __future__ import annotations

import asyncio
import datetime
import math

import pytest
from fastapi import HTTPException

from api_service.routers.time_router import set_time_config
from core.time.time_service import TimeService

UTC = datetime.timezone.utc


class _FakeDb:
    """In-memory stand-in for the time_config table (no service DB needed)."""

    def __init__(self) -> None:
        self.rows: dict[str, str] = {}

    def execute_script(self, sql: str) -> None:
        pass

    def execute(self, sql: str, params=None) -> None:
        if "time_config" in sql and params:
            self.rows[params[0]] = params[1]

    def query_one(self, sql: str, params=None):
        if params and params[0] in self.rows:
            return {"value": self.rows[params[0]]}
        return None


def _service(db: _FakeDb) -> TimeService:
    return TimeService(db)  # real service, real config reload


def _put(svc: TimeService, payload: dict) -> dict:
    return asyncio.run(set_time_config(payload, svc))


def test_router_accepts_infinity_and_persists_it() -> None:
    """KNOWN BASELINE (#303): "Infinity" passes the route, no HTTPException."""
    db = _FakeDb()
    svc = _service(db)
    cfg = _put(svc, {"ratio": "Infinity"})
    assert math.isinf(cfg["ratio"]) and cfg["ratio"] > 0
    assert db.rows["ratio"] == "inf"  # poisoned row is durable


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Infinity", OverflowError),
        ("NaN", ValueError),
        ("1e300", OverflowError),
    ],
)
def test_nonfinite_and_oversized_ratios_wedge_now(raw: str, expected) -> None:
    """KNOWN BASELINE (#303): each accepted ratio makes now() throw."""
    db = _FakeDb()
    svc = _service(db)
    _put(svc, {"ratio": raw})
    assert not math.isfinite(svc.get_ratio()) or svc.get_ratio() > 1e100
    with pytest.raises(expected):
        svc.now()  # the __time__ / __diary__ tabs cannot be built


def test_poisoned_ratio_survives_a_reload_and_still_wedges() -> None:
    """KNOWN BASELINE (#303): _load_config re-reads the bad row with float()."""
    db = _FakeDb()
    _put(_service(db), {"ratio": "Infinity"})
    reloaded = _service(db)  # simulate a restart against the same DB
    assert math.isinf(reloaded.get_ratio())
    with pytest.raises(OverflowError):
        reloaded.now()


def test_control_nonpositive_ratio_is_still_rejected_as_422() -> None:
    """Control (#303): the existing ratio <= 0 guard + router mapping hold."""
    db = _FakeDb()
    svc = _service(db)
    with pytest.raises(HTTPException) as exc:
        _put(svc, {"ratio": "0"})
    assert exc.value.status_code == 422
    assert exc.value.detail == "Ratio must be positive"
    assert "ratio" not in db.rows


def test_control_normal_ratio_keeps_now_a_datetime() -> None:
    """Control (#303): a sane positive ratio is unaffected and still usable."""
    db = _FakeDb()
    svc = _service(db)
    cfg = _put(svc, {"ratio": "2.5"})
    assert cfg["ratio"] == 2.5
    assert isinstance(svc.now(), datetime.datetime)
    assert _service(db).get_ratio() == 2.5
