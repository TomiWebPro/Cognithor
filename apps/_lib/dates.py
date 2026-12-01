"""Shared date parsing for app handlers (issue #452).

One contract replacing three divergent ``_parse_date`` locals (claim_audit,
source_rank, temporal_audit): strip input, accept a strict full date first,
then ``YYYY | YYYY-MM | YYYY-MM-DD`` with month/day defaulting to 1 when
``allow_partial`` is set. Returns ``date | None``, or ``(date | None, error)``
with ``with_error=True``.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Optional, Union

_DATE_RE = re.compile(r"^(\d{4})(?:-(\d{1,2})(?:-(\d{1,2}))?)?$")
_FULL_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")

DateResult = Union[Optional[date], tuple[Optional[date], str]]


def parse_date(value: object, *, with_error: bool = False,
               allow_partial: bool = True, slice_prefix: bool = True,
               year_range: Optional[tuple[int, int]] = None) -> DateResult:
    """Parse an app-supplied date value.

    Full-date handling mirrors the callers being unified: with
    ``slice_prefix=True`` (claim_audit, source_rank) the first 10 chars go
    through ``date.fromisoformat``, so trailing time parts are tolerated;
    with ``slice_prefix=False`` (temporal_audit) the whole string must be a
    strict ``YYYY-MM-DD`` shape first. ``allow_partial=False`` reproduces
    source_rank's strict full-date-only behavior; ``allow_partial=True``
    additionally accepts ``YYYY`` / ``YYYY-MM`` with month/day defaulting
    to 1. ``year_range=(lo, hi)`` gates partial shapes only (claim_audit's
    bare-year rule never restricted full dates).
    """
    if value in (None, ""):
        return (None, "") if with_error else None
    s = str(value).strip()

    def _in_range(d: date) -> bool:
        return year_range is None or year_range[0] <= d.year <= year_range[1]

    def _ok(d: date):
        return (d, "") if with_error else d

    def _bad(want_suffix: bool):
        if with_error:
            if want_suffix:
                return None, f"invalid date {s!r} (want YYYY|YYYY-MM|YYYY-MM-DD)"
            return None, f"invalid date {s!r}"
        return None

    if _FULL_RE.match(s):
        try:
            return _ok(date.fromisoformat(s))
        except ValueError:
            pass
    elif slice_prefix:
        try:
            return _ok(date.fromisoformat(s[:10]))
        except ValueError:
            pass
    if allow_partial:
        m = _DATE_RE.match(s)
        if m:
            try:
                part = date(int(m.group(1)), int(m.group(2) or 1),
                            int(m.group(3) or 1))
            except ValueError:
                part = None
            if part is not None and _in_range(part):
                return _ok(part)
            return _bad(False)
        return _bad(True)
    return _bad(False)
