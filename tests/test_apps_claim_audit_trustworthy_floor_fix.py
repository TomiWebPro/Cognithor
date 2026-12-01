"""Low-confidence claims are not trustworthy (#365).

Issue #365: the drift ``trustworthy`` verdict reused ``confidence_delta``
(a *change* threshold, default 15) as an absolute confidence floor, so a
stable claim rated 20/100 reported ``trustworthy=yes`` with an empty
``next_action``. The verdict now uses the ``min_confidence`` floor (default
60), matching challenge mode.
"""

from __future__ import annotations

from apps.claim_audit.handler import ClaimAuditHandler


def _drift(confidence: int, **kw):
    snaps = [
        {"label": "t1", "verdicts": [
            {"key": "id:c1", "claim": "c1 claim", "stance": "supported",
             "confidence": confidence, "sources": ["s"]}]},
        {"label": "t2", "verdicts": [
            {"key": "id:c1", "claim": "c1 claim", "stance": "supported",
             "confidence": confidence, "sources": ["s"]}]},
    ]
    params = {"agent_id": "t", "mode": "drift", "op": "run",
              "snapshots": snaps, **kw}
    return ClaimAuditHandler().execute(params)


def test_low_confidence_stable_claim_is_not_trustworthy() -> None:
    """A stable claim at 20/100 is not trustworthy and names a next action."""
    out = _drift(20)
    assert out["trustworthy"] is False
    assert out["verdict"] == "trustworthy=no"
    assert out["next_action"] != ""


def test_high_confidence_stable_claim_stays_trustworthy() -> None:
    """A stable claim at 80/100 keeps the trustworthy verdict (no regression)."""
    out = _drift(80)
    assert out["trustworthy"] is True
    assert out["verdict"] == "trustworthy=yes"
    assert out["next_action"] == ""


def test_custom_floor_is_honored() -> None:
    """An explicit min_confidence overrides the default floor."""
    assert _drift(50, min_confidence=40)["trustworthy"] is True
    assert _drift(50, min_confidence=60)["trustworthy"] is False
