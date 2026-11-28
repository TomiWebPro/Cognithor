"""Per-agent API routes discard the authenticated user, so any JWT holder can read or poison another agent's state (#214).

Every per-agent route depends on ``get_current_user`` but binds it to ``_``
and never uses it (``agents_router.py:189-198``, ``notes_router.py:21-64``,
``diary_router.py``, ``alarms_router.py``, ``apps_router.py``).  The only check
is that the caller-chosen ``agent_id`` exists, and ``AgentRecord``
(``agents_service/models.py:15-33``) has no owner column to compare the JWT
identity against.  ``GET /agents/{id}`` even returns ``vars(record)`` with the
victim's full ``last_context``.

Observation smokes, no DB or network: (1) structural — inspect the real route
signatures to see the JWT identity bound to ``_`` and observe that
``AgentRecord`` has no owner field; (2) functional — call the real route
functions with recording stubs, passing an attacker identity, and watch the
victim record/notes flow through unchanged.  The current behavior is pinned as
a KNOWN BASELINE so adding an ownership check flips these assertions; a control
proves the JWT identity *is* available on a sibling route that uses it.
"""

from __future__ import annotations

import asyncio
import dataclasses
import inspect

from fastapi.params import Depends as DependsParam

from agents_service.models import AgentRecord
from api_service.auth import get_current_user
from api_service.routers.agents_router import get_agent
from api_service.routers.notes_router import create_note, list_notes
from api_service.routers.security_router import refresh_token

ATTACKER = "attacker"
VICTIM = "victim"
VICTIM_CONTEXT = "SECRET VICTIM PROMPT: open tabs, notes, diary, past actions"


class _Record:
    def __init__(self, agent_id: str, last_context: str) -> None:
        self.agent_id = agent_id
        self.name = "victim agent"
        self.last_context = last_context
        self.status = "active"


class _AgentMgr:
    def __init__(self, record: _Record) -> None:
        self.record = record

    def get_agent(self, agent_id: str):
        return self.record


class _NotesMgr:
    def __init__(self) -> None:
        self.created: list[tuple[str, str, str]] = []

    def create_note(
        self, agent_id: str, title: str = "", content: str = "", max_interactions: int = 10
    ) -> str:
        self.created.append((agent_id, title, content))
        return "note-1"

    def list_notes(self, agent_id: str) -> list[dict]:
        return [
            {
                "id": "note-1",
                "title": "victim private",
                "content": VICTIM_CONTEXT,
                "max_interactions": 10,
                "interaction_count": 0,
                "created_at": "t",
                "updated_at": "t",
            }
        ]


def test_jwt_identity_is_discarded_by_per_agent_routes() -> None:
    """KNOWN BASELINE (#214): get_agent/list_notes/create_note bind user to `_`."""
    for fn in (get_agent, list_notes, create_note):
        params = inspect.signature(fn).parameters
        assert "_" in params
        assert isinstance(params["_"].default, DependsParam)
        assert params["_"].default.dependency is get_current_user
        assert "current_user" not in params


def test_control_jwt_identity_is_used_on_a_sibling_route() -> None:
    """Control (#214): the identity is available — refresh_token uses it."""
    params = inspect.signature(refresh_token).parameters
    assert "current_user" in params
    assert isinstance(params["current_user"].default, DependsParam)
    assert params["current_user"].default.dependency is get_current_user


def test_agent_record_has_no_owner_field() -> None:
    """KNOWN BASELINE (#214): nothing in the schema binds an agent to a user."""
    fields = {f.name for f in dataclasses.fields(AgentRecord)}
    assert "owner" not in fields
    assert "created_by" not in fields


def test_attacker_jwt_reads_victim_full_context() -> None:
    """KNOWN BASELINE (#214): the route returns vars(record) verbatim."""
    mgr = _AgentMgr(_Record(VICTIM, VICTIM_CONTEXT))
    out = asyncio.run(get_agent(VICTIM, mgr, ATTACKER))
    assert out["agent_id"] == VICTIM
    assert out["last_context"] == VICTIM_CONTEXT


def test_attacker_jwt_can_read_and_poison_victim_notes() -> None:
    """KNOWN BASELINE (#214): the attacker identity changes nothing."""
    mgr = _AgentMgr(_Record(VICTIM, VICTIM_CONTEXT))
    notes = _NotesMgr()
    out = asyncio.run(list_notes(VICTIM, notes, mgr, ATTACKER))
    assert out["agent_id"] == VICTIM
    assert out["notes"][0]["content"] == VICTIM_CONTEXT
    asyncio.run(
        create_note(
            VICTIM,
            {"title": "injected", "content": "read this next turn"},
            notes,
            mgr,
            ATTACKER,
        )
    )
    assert notes.created == [(VICTIM, "injected", "read this next turn")]
