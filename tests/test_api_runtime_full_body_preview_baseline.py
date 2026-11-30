"""The operator runtime endpoints load every full diary/note body for a 200-char preview (#315).

``GET /agents/{id}/runtime`` (``api_service/routers/agents_router.py:122-186``)
and ``GET /agents/runtime`` (``:25-90``) fetch whole rows — including the full
``content`` column — only to compute a count and a ``[:200]`` preview. The
bounded readers added by #203 (``DiaryService.count_entries`` / ``limit=``)
exist but these callers still use the unbounded ``list_entries`` /
``batch_list_entries`` / ``list_notes`` / ``batch_list_notes`` paths, whose SQL
is a ``SELECT *`` with no ``LIMIT``.

Observation smokes: the real async routes and ``_build_runtime`` are driven
with recording stand-ins to watch the full rows reach the router and the
200-char preview discard the rest, plus a direct probe of the real readers'
SQL to show the default call has no ``LIMIT`` while the #203 ``limit=`` does.
No wording snapshots, ids or timestamps. Pinned as a KNOWN BASELINE so a
gate-landed count/latest-reader migration flips these into bounded queries.
"""

from __future__ import annotations

import asyncio
import inspect
from types import SimpleNamespace

from api_service.routers import agents_router
from core.diary.diary_service import DiaryEntry, DiaryService
from core.notes.notes_handler import NotesManager

AGENT_A = "agent-a"
AGENT_B = "agent-b"


def _agent(aid=AGENT_A):
    return SimpleNamespace(agent_id=aid, context_window=4096)


class _Config:
    """The operator identity sees every agent (issue #214 scoping)."""

    def is_admin(self, username):
        return True


class _Diary:
    """Recording stand-in for DiaryService at the router boundary."""

    def __init__(self, entries):
        self.entries = entries
        self.calls = []

    def list_entries(self, *a, **k):
        self.calls.append((a, k))
        return self.entries

    def batch_list_entries(self, *a, **k):
        self.calls.append((a, k))
        return {aid: self.entries for aid in a[0]}


class _Notes:
    """Recording stand-in for NotesManager at the router boundary."""

    def __init__(self, notes):
        self.notes = notes
        self.calls = []

    def list_notes(self, *a, **k):
        self.calls.append((a, k))
        return self.notes

    def batch_list_notes(self, *a, **k):
        self.calls.append((a, k))
        return {aid: self.notes for aid in a[0]}


def _request(diary=None, notes=None):
    state = SimpleNamespace(
        past_actions_svc=SimpleNamespace(
            get_recent_actions=lambda *a, **k: [],
            batch_get_recent_actions=lambda *a, **k: {},
        ),
        notes_manager=notes if notes is not None else _Notes([]),
        diary_svc=diary if diary is not None else _Diary([]),
        alarm_service=SimpleNamespace(
            list_alarms=lambda *a, **k: [],
            batch_list_alarms=lambda *a, **k: {},
        ),
        app_tab_mgr=SimpleNamespace(
            list_open_apps=lambda *a, **k: [],
            batch_list_open_apps=lambda *a, **k: {},
        ),
        agent_app_mgr=SimpleNamespace(
            list_agent_apps=lambda *a, **k: [],
            batch_list_agent_apps=lambda *a, **k: {},
        ),
    )
    return SimpleNamespace(app=SimpleNamespace(state=state))


def _diary_entries():
    # 5 rows of 5000 chars each: ~25 KB materialized for a 200-char preview.
    return [DiaryEntry(content=("D" * 5000) + str(i)) for i in range(5)]


def _notes():
    return [
        {"id": f"n{i}", "title": "t", "content": ("N" * 5000) + str(i),
         "created_at": "2026-01-01"}
        for i in range(4)
    ]


def test_build_runtime_materializes_every_diary_row_for_a_200_char_preview():
    """KNOWN BASELINE (#315): list_entries(agent_id) — no limit/count reader."""
    entries = _diary_entries()
    diary = _Diary(entries)
    result = agents_router._build_runtime(_agent(), None, _request(diary=diary))

    assert result["diary_count"] == len(entries)
    assert result["latest_diary"] == entries[0].content[:200]
    assert len(result["latest_diary"]) == 200
    # The full body was fetched; only the slice is rendered.
    assert diary.calls == [((AGENT_A,), {})]

    src = inspect.getsource(agents_router._build_runtime)
    assert "diary_svc.list_entries(agent.agent_id)" in src
    assert "count_entries" not in src
    assert "limit=" not in src


def test_build_runtime_materializes_every_note_for_a_200_char_preview():
    """KNOWN BASELINE (#315): list_notes(agent_id) — no preview/count variant."""
    notes = _notes()
    svc = _Notes(notes)
    result = agents_router._build_runtime(_agent(), None, _request(notes=svc))

    assert result["notes_count"] == len(notes)
    assert result["notes"][0]["content"] == notes[0]["content"][:200]
    assert len(result["notes"][0]["content"]) == 200
    assert svc.calls == [((AGENT_A,), {})]

    src = inspect.getsource(agents_router._build_runtime)
    assert "notes_mgr.list_notes(agent.agent_id)" in src


def test_list_agents_runtime_batch_loads_full_bodies_for_all_agents():
    """KNOWN BASELINE (#315): one unbounded batch fetch per service, previewed."""
    entries, notes = _diary_entries(), _notes()
    diary, svc_notes = _Diary(entries), _Notes(notes)
    mgr = SimpleNamespace(list_agents=lambda: [_agent(AGENT_A), _agent(AGENT_B)])
    req = _request(diary=diary, notes=svc_notes)

    result = asyncio.run(
        agents_router.list_agents_runtime(
            agent_mgr=mgr,
            request=req,
            config_mgr=_Config(),
            current_user="tester",
        )
    )

    assert [r["agent"]["agent_id"] for r in result] == [AGENT_A, AGENT_B]
    assert diary.calls == [(([AGENT_A, AGENT_B],), {})]
    assert svc_notes.calls == [(([AGENT_A, AGENT_B],), {})]
    for row in result:
        assert row["diary_count"] == len(entries)
        assert row["latest_diary"] == entries[0].content[:200]
        assert row["notes_count"] == len(notes)
        assert row["notes"][0]["content"] == notes[0]["content"][:200]

    src = inspect.getsource(agents_router.list_agents_runtime)
    assert "diary_svc.batch_list_entries(agent_ids)" in src
    assert "notes_mgr.batch_list_notes(agent_ids)" in src


class _RecordingSvc:
    """Records SQL built by the real DiaryService / NotesManager readers."""

    def __init__(self):
        self.calls = []

    def execute_script(self, sql):
        pass

    def execute(self, sql, params=None):
        pass

    def query(self, sql, params=None):
        self.calls.append(("SELECT", sql, tuple(params or ())))
        return []

    def query_one(self, sql, params=None):
        self.calls.append(("SELECT", sql, tuple(params or ())))
        return {"n": 0}


def test_default_readers_select_star_without_limit_control_limit_exists():
    """KNOWN BASELINE (#315): default readers unbounded; #203 limit= bounded."""
    svc = _RecordingSvc()
    diary = DiaryService(svc)
    notes = NotesManager(svc)

    svc.calls.clear()
    diary.list_entries(AGENT_A)
    assert len(svc.calls) == 1
    assert "SELECT *" in svc.calls[0][1]
    assert "LIMIT" not in svc.calls[0][1]

    svc.calls.clear()
    diary.batch_list_entries([AGENT_A, AGENT_B])
    assert len(svc.calls) == 1
    assert "SELECT *" in svc.calls[0][1]
    assert "LIMIT" not in svc.calls[0][1]

    svc.calls.clear()
    notes.list_notes(AGENT_A)
    assert "LIMIT" not in svc.calls[0][1]
    svc.calls.clear()
    notes.batch_list_notes([AGENT_A, AGENT_B])
    assert "LIMIT" not in svc.calls[0][1]

    # Control (#203): the bounded reader is present upstream — these router
    # call sites just never opt into it.
    svc.calls.clear()
    diary.list_entries(AGENT_A, limit=5)
    assert "LIMIT ?" in svc.calls[0][1]


def test_control_runtime_response_shape_keeps_count_and_preview_keys():
    """Control (#315): the count/preview keys exist even with no services."""
    result = agents_router._build_runtime(_agent(), None, _request())
    for key in ("diary_count", "latest_diary", "notes", "notes_count"):
        assert key in result
    assert result["diary_count"] == 0
    assert result["latest_diary"] is None
    assert result["notes"] == []
    assert result["notes_count"] == 0
