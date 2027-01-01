"""``__past_actions__`` renders a generous, SQL-projected tail of each action.

History (#453): the tab used to fetch every full body (``SELECT *``) only to
render ``display[:97] + "..."``. The current contract:

* ``get_recent_action_meta`` projects the bounded tail in SQL
  (``substr(..., 1, MAX_DISPLAY_CHARS + 1)``) and never loads full bodies;
* ``generate_tab_interface`` renders from that projection;
* the tail is generous (``MAX_DISPLAY_CHARS``), because history is what the
  agent reasons from - it is a hard bound, not a token-economy choice;
* content is preferred over summary, so an app result body reaches the model
  instead of the one-line label;
* ``get_recent_actions`` stays lossless for API callers.

Observation smokes, no DB/network and no wording snapshots.
"""

from __future__ import annotations

import inspect

from app_check import ROOT  # noqa: F401  -- puts ROOT on sys.path

from core.past_action.past_actions import (
    MAX_DISPLAY_CHARS,
    PastActionsService,
)

AGENT = "agent-453"
ANCHOR = "ANCHOR-ONLY-IN-THE-FULL-BODY"
TAIL_MARK = "visible-tail-omega"
BIG = "filler-start-" + "X" * 70000 + ANCHOR + TAIL_MARK


class _Db:
    """Recording stand-in for SecureDbService: one projected row, no real SQL."""

    def __init__(self, row: dict) -> None:
        self.row = row
        self.queries: list[tuple[str, tuple]] = []

    def query(self, sql: str, params: tuple = ()) -> list[dict]:
        self.queries.append((sql, tuple(params)))
        return [self.row]


def _meta_row(display: str) -> dict:
    return {
        "id": 1,
        "role": "assistant",
        "app_id": None,
        "bot_timestamp": None,
        "display": display,
    }


def test_renderer_uses_the_meta_projection_fix() -> None:
    """FIXED (#453): generate_tab_interface renders from the SQL projection."""
    src = inspect.getsource(PastActionsService.generate_tab_interface)
    assert "self.get_recent_action_meta(agent_id, max_count)" in src
    assert "max_display_chars()" in src
    assert "display = a.summary if a.summary else a.content" not in src


def test_meta_projection_bounds_the_tail_in_sql_and_prefers_content_fix() -> None:
    """FIXED (#453): substr projection; content wins over the summary label."""
    db = _Db(_meta_row("x" * 50))
    svc = PastActionsService.__new__(PastActionsService)
    svc._svc = db  # type: ignore[assignment]

    rows = svc.get_recent_action_meta(AGENT, 15)

    sql, params = db.queries[0]
    assert "substr(" in sql
    assert str(MAX_DISPLAY_CHARS + 1) in sql  # bounded in SQL, not in Python
    assert "COALESCE(NULLIF(content, ''), summary, '')" in sql
    assert "SELECT *" not in sql
    assert params == (AGENT, 15)
    assert rows[0]["display"] == "x" * 50


def test_render_shows_a_generous_tail_but_is_still_bounded_fix() -> None:
    """FIXED (#453): MAX_DISPLAY_CHARS are shown; longer rows stay bounded."""
    ps = PastActionsService.__new__(PastActionsService)
    shown = "short-but-useful " * 100  # ~1700 chars, well under the cap
    ps.get_recent_action_meta = lambda agent_id, max_count: [  # type: ignore[assignment]
        _meta_row(shown),
        _meta_row(BIG[: MAX_DISPLAY_CHARS + 1]),
    ]

    rendered = ps.generate_tab_interface(AGENT, 15)
    lines = [ln for ln in rendered.splitlines() if "HARNESS:" in ln]

    assert len(lines) == 2
    assert shown.strip() in lines[0]  # not truncated
    long_display = lines[1].split("HARNESS:", 1)[1].strip()
    assert long_display.endswith("...")
    assert len(long_display) == MAX_DISPLAY_CHARS
    assert ANCHOR not in rendered  # still bounded


def test_get_recent_actions_stays_lossless_for_api_callers() -> None:
    """Control: the full-body read remains available outside the tab."""
    conv = inspect.getsource(PastActionsService._row_to_record)
    assert 'content=row["content"]' in conv
