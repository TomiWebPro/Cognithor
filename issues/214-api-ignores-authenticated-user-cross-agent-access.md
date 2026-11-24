# [P0] API ignores the authenticated user — any JWT holder can read and poison every agent's state

- Status: open
- Area: security
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `api_service/auth.py:67-106` — `get_current_user` returns the JWT `sub` (username); callers discard it
  - `agents_service/models.py:15-33` — `AgentRecord` has **no** owner/created_by field
  - `api_service/routers/agents_router.py:189-198` — `GET /agents/{agent_id}` returns `vars(record)`, including `last_context` (the full rebuilt prompt)
  - `api_service/routers/agents_router.py:201-233,236-273` — create/update with `user = Depends(get_current_user)` bound to `_`
  - `api_service/routers/notes_router.py:21-64,67-138` — list/create/GET/PUT/DELETE/extend; owner scoping uses a caller-supplied `agent_id`, the JWT user is `_`
  - `api_service/routers/diary_router.py:21-62`, `api_service/routers/alarms_router.py:21-68`, `api_service/routers/apps_router.py:174-202,257-271` — same shape
  - `api_service/routers/settings_router.py:92-106` — multiple distinct users are supported (`POST /settings/users`)

## Problem

Every authenticated route depends on `get_current_user` but binds the result to `_` and never uses it. The only authorization check is existence of the caller-chosen `agent_id`:

```python
# api_service/routers/notes_router.py:21-31
@router.get("/agents/{agent_id}/notes")
async def list_notes(
    agent_id: str,
    ...
    _: str = Depends(get_current_user),      # authenticated user discarded
):
    agent = agent_mgr.get_agent(agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    notes = notes_manager.list_notes(agent_id)   # any agent's notes
```

`AgentRecord` (`agents_service/models.py:15-33`) has no owner column, so there is nothing to compare the JWT identity against. Verified by reading the code: `grep -rn "get_current_user" api_service/routers/*.py` shows every binding is `_: str = Depends(get_current_user)` except `security_router.py:82` and `settings_router.py:113`, which change the caller's own password/settings. There is no ownership middleware in `main.py`.

Concrete attack with two valid accounts:

1. `POST /settings/users` creates user B; `POST /token` yields B's JWT (multi-user is an advertised feature, `settings_router.py:92-106`).
2. `GET /agents/<victim>` with B's JWT returns `vars(record)` including `last_context` — the victim's entire rebuilt prompt: open tabs, notes, diary, past actions.
3. `GET /agents/<victim>/notes`, `/diary`, `/alarms` return all of the victim's private memory.
4. `POST /agents/<victim>/notes`, `PUT /agents/<victim>/apps/<app>/config`, `POST .../alarms` write state the victim agent will read on its next turn — cross-agent memory poisoning and behavior change.

The row-level owner scoping added by #144/#145/#027 does **not** help: it scopes rows to the attacker-supplied `agent_id`, which the attacker freely names. This is distinct from #107 (a *model* forging `agent_id` inside one turn) and #194 (password rotation not revoking JWTs). No open issue covers absent JWT→agent ownership binding.

## Why it matters (vision link)

VISION.md:8 makes JWT the security boundary ("security is JWT + AES-256-GCM + optional SQLCipher"); VISION.md:26-27 promises "Safe by default"; VISION.md:31 lists secrets/security as the first audit lens. Returning another tenant's `last_context` and allowing note injection defeats the boundary entirely. VISION.md:22-23 requires the human to observe a faithful agent world — a shared, cross-user agent world is not the one the victim rehearses.

## Suggested fix

API-layer fix (same frozen-core auth exception already used by #153/#198 — this is an authorization surface, not an app capability). One session:

1. Add an `owner` field to `AgentRecord` (`agents_service/models.py`) and to the agents DB schema with a migration/default for existing rows; set it to the JWT `sub` in `create_agent` (`agents_router.py:224-232`).
2. Add one shared dependency in `api_service/auth.py`, e.g. `require_agent_owner(agent_mgr, agent_id, current_user) -> AgentRecord`, returning 404 on mismatch. Replace every `_: str = Depends(get_current_user)` in the per-agent routers (agents, notes, diary, alarms, apps) with `current_user: str` and call the dependency before reading/writing state. Do **not** weaken #144/#145's row scoping — keep both checks.
3. Leave global/admin surfaces (`providers`, `settings`, `security`) on the existing auth-only rule, but document in `api_service/api_documentation.md` which routes are per-owner.
4. Verify by observation with the FastAPI test client: create users A and B plus one agent each; confirm B receives 404 on every `/agents/<A>/...` route and cannot inject a note into A, while A still reads/writes its own state. Confirm an existing agent with a default owner still works after migration.

## Builder notes

