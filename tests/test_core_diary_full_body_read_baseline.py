"""The ``__diary__`` tab reads a tail of the day's body, not all of it (#326).

``DiaryHandler.generate_interface`` calls ``DiaryService.get_entry_tail``,
which computes the tail and the total line/char counts in SQL, so a large
append-only day is not transferred and re-split on every rebuild. ``get_entry``
stays lossless for ``list_diary``. The file keeps its original name.

Observation smokes, no DB or network: a structural look at the handler's fetch
and the service SQL, then the real ``generate_interface`` with a recording
diary stand-in holding a 70 KB body. No wording snapshots beyond the
truncation marker.
"""

from __future__ import annotations

import inspect

from app_check import ROOT  # puts ROOT on sys.path

from core.diary.diary_handler import DiaryHandler, _DIARY_TAB_MAX_CHARS
from core.diary.diary_service import DiaryService

AGENT = "agent-326"
TODAY = "2000-01-02"
ANCHOR = "ANCHOR-LINE-ONLY-IN-FULL-BODY"
TAIL = ["tail-alpha", "tail-beta", "tail-omega"]
BODY = "\n".join(
    [ANCHOR]
    + [f"filler-{i:03d}-" + "x" * 90 for i in range(700)]
    + TAIL
)


class _DiarySvc:
    """Recording stand-in for DiaryService (no real DB)."""

    def __init__(self, content: str) -> None:
        self.entry = SimpleEntry(content)
        self.get_calls: list[tuple[str, str]] = []

    def _today(self, time_svc=None) -> str:
        return TODAY

    def get_entry_tail(self, agent_id: str, date: str, max_chars: int = 1200):
        self.get_calls.append((agent_id, date))
        body = self.entry.content
        return {
            "total_chars": len(body),
            "total_lines": body.count("\n") + 1,
            "tail": body[-max_chars:],
        }

    def get_entry(self, agent_id: str, date: str):
        raise AssertionError("the diary tab must not load the full body")


class SimpleEntry:
    """Minimal stand-in exposing the fields the handler reads."""

    def __init__(self, content: str) -> None:
        self.content = content


class _Svc:
    """Recording stand-in for SecureDbService (no real DB)."""

    def __init__(self, content: str) -> None:
        self.content = content
        self.queries: list[tuple[str, tuple]] = []

    def query_one(self, sql: str, params: tuple = ()) -> dict:
        self.queries.append((sql, params))
        return {
            "id": 1,
            "agent_id": AGENT,
            "date": TODAY,
            "content": self.content,
            "created_at": "2000-01-02T00:00:00+00:00",
            "updated_at": "2000-01-02T00:00:00+00:00",
        }


def test_handler_fetches_via_the_tail_reader_not_get_entry() -> None:
    """#326: the render calls get_entry_tail, which slices in SQL."""
    src = inspect.getsource(DiaryHandler.generate_interface)
    assert "self._diary_svc.get_entry_tail(" in src
    assert "self._diary_svc.get_entry(" not in src
    assert "substr(content, -?)" in inspect.getsource(DiaryService.get_entry_tail)


def test_get_entry_sql_reads_the_full_body_without_a_limit() -> None:
    """#326: get_entry stays lossless; list_diary depends on it."""
    src = inspect.getsource(DiaryService.get_entry)
    assert "SELECT * FROM agent_diary WHERE agent_id = ? AND date = ?" in src
    assert "LIMIT" not in src
    assert "substr" not in src


def test_real_get_entry_returns_the_whole_unbounded_body() -> None:
    """#326: the full-body reader still returns the whole day."""
    svc = _Svc(BODY)
    ds = DiaryService.__new__(DiaryService)
    ds._svc = svc  # type: ignore[assignment]

    entry = ds.get_entry(AGENT, TODAY)

    assert entry is not None
    assert entry.content == BODY  # no cap/truncation on the service side
    assert len(entry.content) > _DIARY_TAB_MAX_CHARS
    sql, params = svc.queries[0]
    assert "SELECT * FROM agent_diary" in sql
    assert "LIMIT" not in sql
    assert params == (AGENT, TODAY)


def test_every_render_reads_the_tail_and_shows_the_totals() -> None:
    """#326: each rebuild asks for the tail; earlier lines are not shown."""
    svc = _DiarySvc(BODY)
    handler = DiaryHandler(diary_svc=svc, time_svc=None)  # type: ignore[arg-type]

    rendered = handler.generate_interface({"agent_id": AGENT})
    rendered_again = handler.generate_interface({"agent_id": AGENT})

    assert svc.get_calls == [(AGENT, TODAY), (AGENT, TODAY)]

    assert ANCHOR not in rendered
    assert "filler-000" not in rendered
    assert TAIL[-1] in rendered
    assert "earlier entry truncated" in rendered
    assert str(len(BODY.split("\n"))) in rendered
    assert str(len(BODY)) in rendered
    assert rendered == rendered_again  # same tail, byte-identical across turns
