"""Shared severity/finding primitives for code-gate apps.

Single canonical implementation; each app passes its own alias table and
``unknown_rank`` so existing observable behavior is preserved per call site.
"""
from __future__ import annotations

from typing import Any, Optional

SEV_RANK = {"low": 0, "medium": 1, "high": 2, "critical": 3}

SEV_ALIASES = {
    "severe": "critical", "fatal": "critical", "critical": "critical", "crit": "critical",
    "high": "high", "hi": "high",
    "moderate": "medium", "medium": "medium", "med": "medium",
    "convention": "medium",
    "low": "low", "refactor": "low", "minor": "low", "info": "low",
}


def finding(**kv: Any) -> dict:
    """Build a finding dict over the canonical default schema."""
    f = {"severity": "medium", "rule": "", "file": "", "line": 0,
         "symbol": "", "message": "", "reason": ""}
    f.update(kv)
    return f


def norm_severity(raw: Any, aliases: Optional[dict] = None) -> tuple[str, bool]:
    """Normalize a severity string; returns ``(canonical, recognized)``."""
    table = aliases if aliases is not None else SEV_ALIASES
    s = str(raw or "").strip().lower()
    if s in SEV_RANK:
        return s, True
    if s in table and table[s] in SEV_RANK:
        return table[s], True
    return "medium", False


def at_floor(sev: Any, floor: Any, *, unknown_rank: int = 1) -> bool:
    """True when ``sev`` ranks at or above ``floor`` (unknowns -> ``unknown_rank``)."""
    s = str(sev or "").strip().lower()
    fl = str(floor or "").strip().lower()
    return SEV_RANK.get(s, unknown_rank) >= SEV_RANK.get(fl, 0)


def scan_summary(app_id: str, mode: str, **kv: Any) -> str:
    """One-line ``"<app> <mode>: k=v ..."`` scan summary (skips empty values)."""
    tail = " ".join(f"{k}={v}" for k, v in kv.items() if v != "")
    return f"{app_id} {mode}: {tail}"
