# [P1] Per-turn interface cache hides in-turn mutations from the rebuilt/saved context

- Status: open
- Area: vision
- Found: 2026-11-24 by cognithor-test-audit (run #audit-2026-11-24-issue-finder)
- App/core paths:
  - `core/app/app_manager.py:561-592` — `_interface_render_key` fingerprints only tab metadata/params, never live service state
  - `core/app/app_manager.py:925-939` — `refresh_interface` returns cached text on a key hit
  - `core/app/app_manager.py:1029-1031` — cache is cleared **only** in `advance_turn` (once per turn)
  - `core/app/app_manager.py:1097-1098` — every `get_agent_context` rebuild runs `refresh_interfaces` against that same cache
  - `core/agent/runner.py:122-123` (pre-LLM build) vs `:206-212` (post-command "final context" rebuild)
  - `core/agent/runner.py:418-422` — `edit_note` mutates the note then refreshes the tab with unchanged params
  - `sim_agent_service/simulator.py:434` (one `advance_turn` per dispatch), `:509,759-763` (batched `open`/`edit_note` each emit `_ctx()`)

## Problem

Issue #018 added a per-turn `generate_interface()` cache, cleared at the turn boundary, so a single context build reuses renders. Issue #085 then added a **second** build inside the same turn — after response commands mutate state — so the DB-stored context reflects the world the agent ended in. The cache was never taught about that second build:

```python
# core/app/app_manager.py:930-939
render_key = self._interface_render_key(record)   # note_id/agent_id unchanged by an edit
cached = self._interface_cache.get(tab_id)
if cached is not None and cached[0] == render_key:
    text = cached[1] if cached[1] is not None else record.interface_text
    if text is not None:
        return text                               # <- pre-command text
```

`_interface_render_key` cannot encode note bodies, past-action rows, diary entries or alarms, and nothing clears the cache between the two builds. Consequences:

- `runner.py:208`'s post-command `final_ctx` — saved via `save_agent_context` — still shows the **pre-command** `__note__`, `__past_actions__`, `__diary__` and `__time__` tabs. A turn that executes an app or edits a note writes a stale world snapshot, silently undoing #085.
- `runner.py:418-422`: `edit_note` updates the DB then calls `refresh_interface` on a tab whose params did not change, so the cache hits and the old note body is returned.
- Simulator: in a batch such as `[{"command":"open",...},{"command":"edit_note",...}]`, the `open` at `:509` populates the cache, and the post-edit `_ctx()` renders the **old** body even though the edit reported success. A human rehearsing the turn is shown a state the agent does not have.

Both dispatch paths share the bug, so this is a vision/observability break rather than sim/runner drift.

## Why it matters (vision link)

VISION.md:3-4 — "every turn the world is rebuilt from `generate_interface()`"; VISION.md:22-23 — "a human must always be able to step into the agent's shoes"; agent.md testing rule #1 — observe what the agent actually sees. The saved and rehearsed context is the human's only view of agent state; showing pre-command state after a successful mutation breaks that contract.

## Suggested fix

Make the cache valid for exactly one context build, shared by both paths:

1. Clear `self._interface_cache` at the top of `get_agent_context()` (the `advance_turn` clear becomes redundant but harmless), or bypass the cache in `refresh_interface()` for persistent/`__` tabs whose handlers read live service state the key cannot express. Keep the within-build reuse that #018 wanted.
2. Route runner and simulator through the same change — do not add a runner-only cache clear (that would create drift).
3. Observe: simulator batch `[open note, edit_note]` emits a context tab with the **new** body; a production turn that records a past action / writes a diary entry ends with a saved context whose `__past_actions__` / `__diary__` tabs include that action.

## Builder notes

