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
divergence. Pinned as FIXED: the shared ``apps/_lib/dates.py`` helper has landed
and the three apps delegate to it with flags preserving their contracts
(the documented ``YYYY-MM`` partial normalization in claim_audit is the
only deliberate widening).
"""

from __future__ import annotations

import datetime
import inspect

from app_check import ROOT  # puts ROOT on sys.path

from functools import partial
from apps.temporal_audit.handler import _parse_date as temporal_parse
from apps._lib.dates import parse_date

# claim_audit calls parse_date(..., year_range=(1900, 2099)) inline at its
# single call site (no local copy remains); mirror that call here.
claim_parse = partial(parse_date, year_range=(1900, 2099))
# source_rank likewise calls parse_date(..., allow_partial=False) inline.
rank_parse = partial(parse_date, allow_partial=False)

_LIB = ROOT / "apps" / "_lib"


def test_each_app_owns_a_divergent_local_date_parser_known_baseline() -> None:
    """FIXED (#452): thin adapters over one shared helper."""
    import apps.claim_audit.handler as _ca_mod
    import apps.source_rank.handler as _sr_mod
    ca = inspect.getsource(_ca_mod)
    ta = inspect.getsource(temporal_parse)

    # All three delegate to the shared helper with shape-preserving flags.
    assert "parse_date" in ca and "_YEAR4" not in ca and "def _parse_date" not in ca
    sr = inspect.getsource(_sr_mod)
    assert "parse_date" in sr and "allow_partial=False" in sr and "def _parse_date" not in sr
    assert "parse_date" in ta and "with_error=True" in ta

    # The shared date helper has landed in the gate-owned _lib directory.
    assert (_LIB / "dates.py").exists()
    assert callable(parse_date)


def test_same_model_value_parses_differently_across_the_three_apps_known_baseline() -> None:
    """FIXED (#452): shared helper, preserved per-app shapes."""
    # Bare year: accepted as Jan 1 by two apps, silently rejected by source_rank.
    assert claim_parse("2024") == datetime.date(2024, 1, 1)
    assert rank_parse("2024") is None
    assert temporal_parse("2024") == (datetime.date(2024, 1, 1), "")

    # Year-month: accepted by the shared partial contract (claim_audit
    # newly normalizes it per #452; temporal_audit as before).
    assert claim_parse("2024-05") == datetime.date(2024, 5, 1)
    assert rank_parse("2024-05") is None
    assert temporal_parse("2024-05") == (datetime.date(2024, 5, 1), "")

    # Full date: the one case all three contracts agree on.
    full = datetime.date(2024, 5, 6)
    assert claim_parse("2024-05-06") == full
    assert rank_parse("2024-05-06") == full
    assert temporal_parse("2024-05-06") == (full, "")


def test_invalid_value_is_silent_in_two_apps_but_reported_in_one_known_baseline() -> None:
    """FIXED (#452): 'bad' -> None / None / (None, specific error)."""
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
