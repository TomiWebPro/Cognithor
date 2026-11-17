# [P1] Collapse repeated consecutive past actions to reduce per-turn context bloat (inventive)

- Status: open
- Area: waste
- Found: 2026-11-17 by cognithor-audit (run #current)
- App/core paths:
  - `core/past_action/past_actions.py:188-225` (`generate_tab_interface` renders one line per stored action)
  - `core/past_action/past_actions.py:96-118` (`trim_actions` bounds count only; no semantic compaction)

## Problem
Past actions are part of the world rebuilt every turn. `generate_tab_interface` emits every recent action as its own line:

```python
# core/past_action/past_actions.py:188-225
actions = self.get_recent_actions(agent_id, max_count)
...
for a in actions:
    ...
    display = a.summary if a.summary else a.content
    if len(display) > 100:
        display = display[:97] + "..."
    ...
    lines.append(f"  {ts}{role_label}: {display}")
```

In long-running loops (polling/file-watch checks, repeated tool retries, scheduled routines, or repeated identical harness outcomes), consecutive entries often have the same effective payload (same role/app/summary/display). These duplicates provide little new information but are fully repeated in the persistent Past Actions tab on every subsequent turn, consuming context-window budget that could hold active task state.

## Why it matters (vision link)
`VISION.md`: "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." `agent.md`: state is live tabs, so history rendering must stay lean to keep the harness fast and usable with small/local models.

## Suggested fix
Add a conservative, app-shaped rendering compaction in `core/past_action/past_actions.py` (no DB schema changes required):
1. When rendering, collapse runs of consecutive actions that normalize to the same display signature (e.g. same `role_label`/`app_id` context and same final `display` text, ignoring per-entry timestamps) into a single line with a repeat count, e.g. `  HARNESS [terminal]: exit 0 (stdout 0 chars, stderr 0 chars)  (x4)` while preserving chronological order and keeping the most recent timestamp representative if desired.
2. Keep `max_count` semantics and `trim_actions` storage behavior unchanged; compaction is presentation-only so observability of distinct events is preserved (do not collapse non-identical entries).
3. Ensure truncation (`display[:97]...`) and role/app labeling remain identical to current behavior for non-collapsed entries.
4. (Inventive) Optionally expose a small constant/flag (default on) to disable collapse if exact per-line repetition is ever needed for debugging, but default to lean output.
5. Verify by observing a scripted/simulator session that produces repeated identical actions and confirm the Past Actions tab becomes shorter while distinct actions still appear in order.

## Builder notes
(leave empty; builder fills in what it did + commit)
