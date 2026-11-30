"""``__past_actions__`` fetches each action's full body to render a 100-char tail (#453).

``PastActionsService.get_recent_actions`` (``core/past_action/past_actions.py:
120-132``) is a bare ``SELECT * FROM past_actions ... LIMIT ?``, and
``_row_to_record`` (``:240-262``) copies the whole ``content`` column into the
``PastActionRecord``. ``generate_tab_interface`` (``:185-238``) calls it on
every rebuild but renders at most ``display[:97] + "..."``; for assistant rows
(``summary="response"``) the fetched body is discarded 100% of the time.
Because ``__past_actions__`` is an always-open system tab rebuilt twice per
turn, the harness pays to load material it immediately throws away.

Observation smokes, no DB/network and no wording snapshots: structural facts
(``SELECT *``, the full-column copy, and the absent meta-only helper) plus
functional stand-ins showing the whole body is fetched on every render while
only a bounded tail reaches the interface. Pinned as a KNOWN BASELINE (agent.md:
observe, don't assert) so a projected, SQL-side tail read flips these facts.
No core/app edits.
"""

from __future__ import annotations

import inspect

from app_check import ROOT  # noqa: F401  -- puts ROOT on sys.path

from core.past_action.past_actions import PastActionRecord, PastActionsService

AGENT = "agent-453"
ANCHOR = "ANCHOR-ONLY-IN-THE-FULL-BODY"
TAIL_MARK = "visible-tail-omega"
# The rendered line takes the first 97 chars; these markers live past that cut.
BIG = "filler-start-" + "X" * 20000 + ANCHOR + TAIL_MARK


class _Db:
    """Recording stand-in for SecureDbService: one fat row, no real SQL."""

    def __init__(self, row: dict) -> None:
        self.row = row
        self.queries: list[tuple[str, tuple]] = []

    def query(self, sql: str, params: tuple = ()) -> list[dict]:
        self.queries.append((sql, tuple(params)))
        return [self.row]


def _fat_row(*, summary: str | None = None) -> dict:
    return {
        "id": 1,
        "agent_id": AGENT,
        "role": "assistant",
        "content": BIG,
        "app_id": None,
        "summary": summary,
        "created_at": "2000-01-02T00:00:00+00:00",
        "bot_timestamp": None,
    }


class _Svc:
    """Recording stand-in for PastActionsService.get_recent_actions."""

    def __init__(self, record: PastActionRecord) -> None:
        self.record = record
        self.calls: list[tuple[str, int]] = []

    def get_recent_actions(self, agent_id: str, max_count: int = 15) -> list[PastActionRecord]:
        self.calls.append((agent_id, max_count))
        return [self.record]


def _renderer(record: PastActionRecord) -> tuple[PastActionsService, _Svc]:
    ps = PastActionsService.__new__(PastActionsService)
    svc = _Svc(record)
    ps.get_recent_actions = svc.get_recent_actions  # type: ignore[assignment]
    return ps, svc


def test_renderer_uses_full_fetch_and_no_meta_only_helper_known_baseline() -> None:
    """KNOWN BASELINE (#453): generate_tab_interface -> get_recent_actions."""
    src = inspect.getsource(PastActionsService.generate_tab_interface)
    assert "self.get_recent_actions(agent_id, max_count)" in src
    assert "display = a.summary if a.summary else a.content" in src
    assert 'display[:97] + "..."' in src
    assert not hasattr(PastActionsService, "get_recent_action_meta")


def test_get_recent_actions_selects_star_and_materializes_full_body_known_baseline() -> None:
    """KNOWN BASELINE (#453): SELECT * copies the whole 20 KB body into the record."""
    db = _Db(_fat_row())
    svc = PastActionsService.__new__(PastActionsService)
    svc._svc = db  # type: ignore[assignment]

    actions = svc.get_recent_actions(AGENT, 15)

    sql, params = db.queries[0]
    assert "SELECT * FROM past_actions" in sql
    assert "substr" not in sql  # no SQL-side bounded projection
    assert params == (AGENT, 15)
    assert len(actions) == 1
    assert actions[0].content == BIG  # the entire body was fetched, not a tail
    assert len(actions[0].content) > 100

    # The row -> record conversion is what copies every column, content included.
    conv = inspect.getsource(PastActionsService._row_to_record)
    assert 'content=row["content"]' in conv


def test_every_render_fetches_full_body_but_shows_only_the_tail_known_baseline() -> None:
    """KNOWN BASELINE (#453): two rebuilds fetch the body; <=100 chars are shown."""
    ps, svc = _renderer(PastActionRecord(role="user", content=BIG, summary=None))

    rendered1 = ps.generate_tab_interface(AGENT, 15)
    rendered2 = ps.generate_tab_interface(AGENT, 15)

    # The full record is requested again on every rebuild, not fetched once.
    assert svc.calls == [(AGENT, 15), (AGENT, 15)]

    lines = [ln for ln in rendered1.splitlines() if "YOU:" in ln]
    assert len(lines) == 1
    display = lines[0].split("YOU:", 1)[1].strip()
    assert display.endswith("...")
    assert len(display) <= 100

    # Material fetched but discarded from what the human/agent can see.
    assert ANCHOR not in rendered1
    assert TAIL_MARK not in rendered1
    assert rendered1 == rendered2  # same bounded interface across turns


def test_summary_rows_fetch_content_but_render_none_of_it_known_baseline() -> None:
    """KNOWN BASELINE (#453): summary='response' wins; all of content is wasted."""
    ps, svc = _renderer(
        PastActionRecord(role="assistant", content=BIG, summary="response")
    )

    rendered = ps.generate_tab_interface(AGENT, 15)

    assert svc.calls == [(AGENT, 15)]
    assert "HARNESS: response" in rendered
    assert ANCHOR not in rendered
    assert TAIL_MARK not in rendered
