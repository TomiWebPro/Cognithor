"""The ``__diary__`` tab re-reads the whole append-only day body every turn (#326).

``DiaryHandler.generate_interface`` (``core/diary/diary_handler.py:31``) calls
``self._diary_svc.get_entry(agent_id, today)`` on every rebuild, and
``DiaryService.get_entry`` (``core/diary/diary_service.py:93-100``) is a bare
``SELECT * FROM agent_diary`` returning the full, unbounded ``content`` column.
The handler then keeps only the last 12 lines / 1,200 chars (``:43-59``) and
discards the rest. Because ``__diary__`` is a persistent system tab rebuilt
twice per turn on both the API and simulator paths, this full read-and-split is
paid on every rebuild while only a ~1.2 KB tail is rendered.

Observation smokes, no DB or network: (1) structural — inspect the handler's
fetch call, the service's full-body SQL and the absent ``get_entry_tail``
helper; (2) functional — drive the real ``generate_interface`` with a recording
diary stand-in holding a 70 KB body and watch the entire body be fetched on
each render while only the tail survives into the interface, plus drive the
real ``get_entry`` with a recording DB stand-in and see the full body returned
with no ``LIMIT``. Pinned as a KNOWN BASELINE (agent.md: observe, don't assert)
so a tail-only SQL read flips these facts. No wording snapshots are asserted.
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

    def get_entry(self, agent_id: str, date: str):
        self.get_calls.append((agent_id, date))
        return self.entry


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


def test_handler_fetches_via_full_get_entry_not_a_tail_helper() -> None:
    """KNOWN BASELINE (#326): the render calls get_entry, never a tail read."""
    src = inspect.getsource(DiaryHandler.generate_interface)
    assert "self._diary_svc.get_entry(agent_id, today)" in src
    assert "get_entry_tail" not in src
    assert not hasattr(DiaryService, "get_entry_tail")


def test_get_entry_sql_reads_the_full_body_without_a_limit() -> None:
    """KNOWN BASELINE (#326): get_entry is a bare SELECT *, uncapped."""
    src = inspect.getsource(DiaryService.get_entry)
    assert "SELECT * FROM agent_diary WHERE agent_id = ? AND date = ?" in src
    assert "LIMIT" not in src
    assert "substr" not in src


def test_real_get_entry_returns_the_whole_unbounded_body() -> None:
    """KNOWN BASELINE (#326): the service materializes the whole day for the tab."""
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


def test_every_render_fetches_the_full_body_but_shows_only_the_tail() -> None:
    """KNOWN BASELINE (#326): the whole body is paid for twice, tail rendered."""
    svc = _DiarySvc(BODY)
    handler = DiaryHandler(diary_svc=svc, time_svc=None)  # type: ignore[arg-type]

    rendered = handler.generate_interface({"agent_id": AGENT})
    rendered_again = handler.generate_interface({"agent_id": AGENT})

    # The full body was fetched on both rebuilds, not once and cached.
    assert svc.get_calls == [(AGENT, TODAY), (AGENT, TODAY)]

    # Only the bounded tail survives into the interface; the anchor (and all
    # filler) is fetched but discarded from what the human/agent can see.
    assert ANCHOR not in rendered
    assert "filler-000" not in rendered
    assert TAIL[-1] in rendered
    assert "earlier entry truncated" in rendered
    assert str(len(BODY.split("\n"))) in rendered
    assert str(len(BODY)) in rendered
    assert rendered == rendered_again  # same tail, byte-identical across turns
