"""Three apps reimplement model-supplied date parsing with divergent contracts (#452).

``claim_audit``, ``source_rank`` and ``temporal_audit`` each define their own
module-local ``_parse_date`` (``apps/_lib/`` has no date helper), and the three
contracts disagree:

- ``claim_audit`` -> ``date | None``; accepts bare ``YYYY`` as Jan 1 via
  ``_YEAR4``; invalid input yields a silent ``None``.
- ``source_rank`` -> ``date | None``; ``fromisoformat(text[:10])`` only, so
  neither ``YYYY`` nor ``YYYY-MM`` is accepted; invalid input is silent.
- ``temporal_audit`` -> ``(date | None, error)``; ``_DATE_RE`` accepts
  ``YYYY | YYYY-MM | YYYY-MM-DD`` and invalid input yields a specific error.

All three consume values taken from posted/recorded app payloads, so the same
agent data produces different results depending on which app reads it.

Observation smokes, no wording snapshots: structural facts (each app owns a
local parser with a different return shape / regex, and no shared helper has
landed) plus a behavioral matrix over the same four values showing the real
divergence. Pinned as a KNOWN BASELINE so a shared ``apps/_lib/dates.py``
helper flips these facts. No app/core/issue edits.
"""

from __future__ import annotations

import datetime
import inspect

from app_check import ROOT  # puts ROOT on sys.path

from apps.claim_audit.handler import _parse_date as claim_parse
from apps.source_rank.handler import _parse_date as rank_parse
from apps.temporal_audit.handler import _parse_date as temporal_parse

_LIB = ROOT / "apps" / "_lib"


def test_each_app_owns_a_divergent_local_date_parser_known_baseline() -> None:
    """KNOWN BASELINE (#452): three local parsers, three different contracts."""
    ca = inspect.getsource(claim_parse)
    sr = inspect.getsource(rank_parse)
    ta = inspect.getsource(temporal_parse)

    # claim_audit: date | None, bare YYYY -> Jan 1, invalid -> silent None.
    assert "date.fromisoformat(s[:10])" in ca
    assert "_YEAR4.match(s)" in ca
    assert "date(int(s), 1, 1)" in ca

    # source_rank: date | None, fromisoformat only, no partial-date fallback.
    assert "datetime.date.fromisoformat(text[:10])" in sr
    assert "_YEAR4" not in sr and "_DATE_RE" not in sr
    assert "invalid date" not in sr  # silent rejection

    # temporal_audit: (date | None, error) with a YYYY|YYYY-MM|YYYY-MM-DD regex.
    assert "_DATE_RE.match(s)" in ta
    assert "invalid date" in ta  # specific error, not a silent None

    # No shared date helper has landed in the gate-owned _lib directory.
    assert not (_LIB / "dates.py").exists()


def test_same_model_value_parses_differently_across_the_three_apps_known_baseline() -> None:
    """KNOWN BASELINE (#452): one payload value, three different outcomes."""
    # Bare year: accepted as Jan 1 by two apps, silently rejected by source_rank.
    assert claim_parse("2024") == datetime.date(2024, 1, 1)
    assert rank_parse("2024") is None
    assert temporal_parse("2024") == (datetime.date(2024, 1, 1), "")

    # Year-month: accepted only by temporal_audit.
    assert claim_parse("2024-05") is None
    assert rank_parse("2024-05") is None
    assert temporal_parse("2024-05") == (datetime.date(2024, 5, 1), "")

    # Full date: the one case all three contracts agree on.
    full = datetime.date(2024, 5, 6)
    assert claim_parse("2024-05-06") == full
    assert rank_parse("2024-05-06") == full
    assert temporal_parse("2024-05-06") == (full, "")


def test_invalid_value_is_silent_in_two_apps_but_reported_in_one_known_baseline() -> None:
    """KNOWN BASELINE (#452): 'bad' -> None / None / (None, specific error)."""
    assert claim_parse("bad") is None
    assert rank_parse("bad") is None

    date_value, error = temporal_parse("bad")
    assert date_value is None
    assert "invalid date" in error and "bad" in error

    # Empty / None is the only input all three contracts handle identically.
    for blank in (None, ""):
        assert claim_parse(blank) is None
        assert rank_parse(blank) is None
        assert temporal_parse(blank) == (None, "")
