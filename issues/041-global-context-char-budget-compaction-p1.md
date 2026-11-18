# [P1] (Inventive) Add a global per-turn context size budget with deterministic tab compaction

- Status: done
- Area: waste
- Found: 2026-11-16 by cognithor-audit (run #manual)
- App/core paths:
  - `core/app/app_manager.py:545-618` (`get_agent_context`, section assembly)
  - `core/app/app_manager.py:224-260,463-520` (interface generation/rendering inputs)
  - `core/context_window/handler.py` (reports usage but does not enforce)
  - Related: `issues/004-...`, `011-...`, `014-...`, `015-...`, `023-...` cover app-specific/output persistence caps; none enforce a global assembled-context budget

## Problem
Context is rebuilt every turn by concatenating all open tab interfaces (`get_agent_context` builds `sections` from every tab with `interface_text`). There is no global hard/soft budget on the assembled context size. Even when individual apps truncate some fields, combinations of many tabs, large diary/notes/past-actions renders, or a single oversized interface can produce a very large prompt that is paid on every subsequent turn. The context window tab (`__context_window__`) reports `used_tokens` after assembly but cannot prevent overgrowth.

```python
filtered_records = [rec for rec in other_records if rec.interface_text]
sections: list[str] = []
for i, rec in enumerate(filtered_records, start=1):
    if sections:
        sections.append("")
    sections.append(_format_section(rec, i))
context_without_cw = "\n".join(sections)
```
(`core/app/app_manager.py:582-603`)

## Why it matters (vision link)
`VISION.md`: "Lean and fast: context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." A proactive, harness-level budget keeps the agent observable and responsive even when an app misbehaves or state accumulates, without requiring every current/future app to be perfect.

## Suggested fix
Inventive optimization (one session, minimal behavior change, prefer app-manager-level guardrail):
1. Introduce a configurable soft character/token budget for assembled context in `get_agent_context` (e.g. derived from/related to `context_window` or a safe default), applied after collecting tab interfaces but before final join/token accounting.
2. When over budget, deterministically compact lowest-priority sections first (suggested order: oldest/largest non-persistent app tabs' bodies collapsed to header + key metadata + "[compacted: N chars hidden]" marker; preserve persistent/system tabs and essential identifiers like tab ids/close tags/command hints where possible). Keep behavior stable and transparent so a human can still observe what is open.
3. Ensure `__context_window__` reflects post-compaction usage so the agent sees accurate pressure. Avoid mutating stored `interface_text` in DB unless necessary; prefer ephemeral compaction at assembly time.
4. Observe in `python main.py -s` with multiple large tabs/open outputs that context becomes bounded and clearly marked as compacted, while normal small sessions are unchanged.

## Builder notes
Fix dept run (build/fix). Synced first with `git merge main` — clean, no
conflicts (brought in gate/dept commits + issues 135-143).

Selection: the three open P0s are all app-local in dept-owned dirs (#088
`fetch_url`/net, #095 `sqlite_query`/fs, #099 `python_sandbox`/dev) — off-limits
to the fix loop per COORDINATION.md hard rule 4 / dept ownership, and prior fix
runs (#039 notes) use the same reading. Older open P1s #015 (gate-owned
`apps/_lib/` + fs apps), #023/#030/#031 (fs apps) are likewise out of scope.
#041 is the oldest open issue with a concrete, still-present defect entirely in
fix-owned code (`core/app/app_manager.py`). This issue is itself a core-level
guardrail ("prefer app-manager-level guardrail" per its Suggested fix), so a
core change is the intended shape here, not a fallback.

Implemented (core/app/app_manager.py only — no app dirs, no `_lib/`):
- Added `_DEFAULT_CONTEXT_CHAR_BUDGET = 32000` (generous soft default so normal
  sessions are byte-for-byte unchanged), `_CONTEXT_COMPACT_MARKER` and a
  `_compact_tab_section()` helper that collapses a section to its header line
  (`[tab N] ...` incl. tab id/close tag) + `[compacted: N chars hidden]`.
- `AppTabManager.__init__` accepts optional `context_char_budget` and stores it
  as `self.context_char_budget` (runtime-configurable, e.g. for the simulator
  observation).
- New `_apply_context_budget(sections, records)` runs at assembly time in
  `get_agent_context` after section collection but before the final join / token
  accounting. It compacts only non-persistent, non-system app tabs (persistent
  + system tabs are protected), largest body first with oldest `opened_at` as
  tie-break, stopping as soon as the joined context fits the budget. Running
  total is tracked so this is O(n), not a re-join per candidate.
- Purely ephemeral: stored `interface_text` is never written; no DB churn.
  Because it runs before token accounting, `__context_window__` reports
  post-compaction usage. Tab ids/close tags remain in the kept header line.

Verified (observe, don't assert) — `python3 tests/sim_observe.py`, exit 0, full
output read; no tracebacks/regressions, ends `OBSERVE SESSION COMPLETE`. Added
a #041 observation block. Observed (default 32000 budget → 22000 test budget →
restored): context len 23996 → 21566 (<= 22000) → 24249; compaction markers
0/3/0 (normal session unchanged, over-budget context marked, restoring budget
restores full text); context-window usage `Tokens: 5,999` → `5,391` → `6,062`
(post-compaction pressure reflected, then restored). Compacted tabs kept their
`[tab N] ... {close_tab:"..."}` headers; `[Past Actions]`/`[Notes]`/`[Diary]`/
`[Time]` persistent tabs stayed intact.

Commit: `fix: #041 bound assembled context with deterministic tab compaction`.
