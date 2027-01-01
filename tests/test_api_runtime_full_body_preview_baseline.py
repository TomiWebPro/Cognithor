"""The operator runtime endpoints read counts and short previews only (#315).

``GET /agents/{id}/runtime`` and ``GET /agents/runtime`` need a count and a
200-char preview, so they use ``count_entries`` / ``get_latest_preview`` /
``list_note_previews`` and their batch forms instead of loading whole diary and
note bodies. The file keeps its original name.

Observation smokes: the real async routes and ``_build_runtime`` are driven
with recording stand-ins, plus a direct probe of the real readers' SQL. No
wording snapshots, ids or timestamps.
"""

from __future__ import annotations

import asyncio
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
    """Recording stand-in for DiaryService; loading full rows is a failure."""

    def __init__(self, entries):
        self.entries = entries
        self.calls = []

    def count_entries(self, agent_id):
        self.calls.append(("count_entries", agent_id))
        return len(self.entries)

    def get_latest_preview(self, agent_id):
        self.calls.append(("get_latest_preview", agent_id))
        return self.entries[0].content[:200] if self.entries else None

    def batch_counts(self, agent_ids):
        self.calls.append(("batch_counts", list(agent_ids)))
        return {aid: len(self.entries) for aid in agent_ids}

    def batch_latest_previews(self, agent_ids):
        self.calls.append(("batch_latest_previews", list(agent_ids)))
        head = self.entries[0].content[:200] if self.entries else None
        return {aid: head for aid in agent_ids}

    def list_entries(self, *a, **k):
        raise AssertionError("runtime endpoints must not load diary bodies")

    batch_list_entries = list_entries


class _Notes:
    """Recording stand-in for NotesManager; loading full rows is a failure."""

    def __init__(self, notes):
        self.notes = notes
        self.calls = []

    def _previews(self):
        return [dict(n, content=n["content"][:200]) for n in self.notes]

    def list_note_previews(self, agent_id):
        self.calls.append(("list_note_previews", agent_id))
        return self._previews()

    def batch_note_previews(self, agent_ids):
        self.calls.append(("batch_note_previews", list(agent_ids)))
        return {aid: self._previews() for aid in agent_ids}

    def list_notes(self, *a, **k):
        raise AssertionError("runtime endpoints must not load note bodies")

    batch_list_notes = list_notes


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


def test_build_runtime_reads_a_diary_count_and_preview():
    """#315: one COUNT and one head slice, never list_entries()."""
    entries = _diary_entries()
    diary = _Diary(entries)
    result = agents_router._build_runtime(_agent(), None, _request(diary=diary))

    assert result["diary_count"] == len(entries)
    assert result["latest_diary"] == entries[0].content[:200]
    assert len(result["latest_diary"]) == 200
    assert diary.calls == [("count_entries", AGENT_A), ("get_latest_preview", AGENT_A)]


def test_build_runtime_reads_note_previews():
    """#315: preview rows carry the 200-char head, never list_notes()."""
    notes = _notes()
    svc = _Notes(notes)
    result = agents_router._build_runtime(_agent(), None, _request(notes=svc))

    assert result["notes_count"] == len(notes)
    assert result["notes"][0]["content"] == notes[0]["content"][:200]
    assert len(result["notes"][0]["content"]) == 200
    assert svc.calls == [("list_note_previews", AGENT_A)]


def test_list_agents_runtime_batch_reads_previews_for_all_agents():
    """#315: one bounded batch fetch per figure, across all agents."""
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

    both = [AGENT_A, AGENT_B]
    assert [r["agent"]["agent_id"] for r in result] == both
    assert diary.calls == [("batch_counts", both), ("batch_latest_previews", both)]
    assert svc_notes.calls == [("batch_note_previews", both)]
    for row in result:
        assert row["diary_count"] == len(entries)
        assert row["latest_diary"] == entries[0].content[:200]
        assert row["notes_count"] == len(notes)
        assert row["notes"][0]["content"] == notes[0]["content"][:200]


class _RecordingSvc:
    """Records SQL built by the real DiaryService / NotesManager readers."""

    def __init__(self):
        self.calls = []

    def execute_script(self, sql):
        pass

    def execute_script_once(self, name, sql):
        pass

    def execute(self, sql, params=None):
        pass

    def query(self, sql, params=None):
        self.calls.append(("SELECT", sql, tuple(params or ())))
        return []

    def query_one(self, sql, params=None):
        self.calls.append(("SELECT", sql, tuple(params or ())))
        return {"n": 0, "head": None}


def test_full_readers_stay_unbounded_and_preview_readers_are_bounded():
    """#315/#203: full readers are unchanged; the preview readers slice in SQL."""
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

    # The readers the router uses never select a whole body.
    for read in (
        lambda: diary.batch_latest_previews([AGENT_A, AGENT_B]),
        lambda: diary.get_latest_preview(AGENT_A),
        lambda: notes.list_note_previews(AGENT_A),
        lambda: notes.batch_note_previews([AGENT_A, AGENT_B]),
    ):
        svc.calls.clear()
        read()
        assert "substr(content, 1, ?)" in svc.calls[0][1]
        assert "SELECT *" not in svc.calls[0][1]

    # Control (#203): the row-count bound for list_entries.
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
