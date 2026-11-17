# [P1] (Inventive) Add a global per-turn context size budget with deterministic tab compaction

- Status: open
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
(leave empty; builder fills in what it did + commit)
