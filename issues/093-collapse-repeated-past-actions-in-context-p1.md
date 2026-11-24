# [P1] Collapse repeated consecutive past actions to reduce per-turn context bloat (inventive)

- Status: done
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
Fixed in commit `c2b5f2d` (`fix: 093-collapse-repeated-past-actions-in-context-p1`).
Added presentation-only compaction of the persistent Past Actions tab; no storage,
schema, or `max_count` behavior changed.

- `core/past_action/past_actions.py` — `generate_tab_interface` now groups runs
  of consecutive actions whose rendered role/app label + display signature are
  identical into one line with a `(xN)` repeat count. Timestamps are ignored for
  grouping; the most recent timestamp in the run is kept. `trim_actions` and
  stored action rows are untouched; distinct actions still render in
  chronological order and non-collapsed lines are byte-identical to before.
- Added module-level `COLLAPSE_REPEATED_ACTIONS = True` (default on) so exact
  per-line repetition can be restored for debugging.

Verified: `python3 tests/sim_observe.py` EXIT=0, `OBSERVE SESSION COMPLETE`, 0
tracebacks. Direct observation with synthetic records: 4 identical consecutive
actions rendered as one `HARNESS [terminal]: ... (x4)` line with the latest
timestamp; a distinct `YOU` line and a separate `exit 1 (x2)` run stayed in
order. `python3 -m pytest tests/test_apps_file_search.py -q` → `3 passed`, no new
failures vs baseline (only wall-clock timing differed). Hard rules respected:
no `apps/_lib/`, README.md, BATCH-QUEUE.md or `queues/` edits; no dept-owned app
dirs touched; committed locally on `build/test`, nothing pushed.
