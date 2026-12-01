# [P1] `plan_rehearsal` dryrun renders `workflow_params` uncapped while readiness caps the same value at 300 chars

- Status: done
- Area: waste
- Found: 2026-11-30 by cognithor-audit (run #issue-finder-2026-11-30)
- App/core paths:
  - `apps/plan_rehearsal/handler.py:178-184` — `_workflow_hint()` builds the paste-ready handoff with multiplied caps: inner `steps_json` at `max(max_chars * max_steps, 600)` and outer object at `max(max_chars * 2, 400)` (`max_chars` 4,000 default / 20,000 hard max at `:38-39,706`), so the field reaches 8k–40k chars.
  - `apps/plan_rehearsal/handler.py:657-659` — readiness mode bounds the same handoff: `lines.append("  Next: " + _clean_str(nxt, 300))`.
  - `apps/plan_rehearsal/handler.py:669-670` — dryrun mode has no equivalent bound: `lines.append(f"  Workflow: {r['workflow_params']}")` emits the whole blob verbatim.
  - `apps/plan_rehearsal/handler.py:690` — only backstop is a whole-interface `truncate_lines(..., max_chars=_INTERFACE_CHARS)` (`_INTERFACE_CHARS = 7000` at `:32`), which caps total characters, never a single line's width.
  - `core/app/app_manager.py:1136,1144` — interface cache is cleared and every open tab re-rendered on each context build (twice per production turn).
  - `issues/451-plan-apps-multiplied-json-caps-persisted-unrendered.md:10,64-73` — nearest issue; names `plan_rehearsal.workflow_params` only as a *rendered* field in its storage-bloat repro and asks to persist the rendered projection; it never fixes the rendering itself and does not name `:669-670` or the readiness/dryrun asymmetry.

## Problem

The two read modes of the same app disagree about how much of the paste-ready
workflow handoff a human should see:

```python
# apps/plan_rehearsal/handler.py:657-659  (readiness)
nxt = (r.get("workflow_params") or (r.get("hints") or {}).get("card_hint"))
if nxt:
    lines.append("  Next: " + _clean_str(nxt, 300))

# apps/plan_rehearsal/handler.py:669-670  (dryrun)
if r.get("workflow_params"):
    lines.append(f"  Workflow: {r['workflow_params']}")
```

`_workflow_hint()` at `:178-184` is happy to produce 8,000 chars at the default
`max_chars=4,000` (and up to 40,000 at the hard max), because its two caps are
multiplied by `max_steps` and by 2 instead of honoring the declared value.
Readiness deliberately reduces that to 300 chars for display; dryrun does not.

Measured read-only against this checkout using `PlanRehearsalHandler.execute()`
with 12 steps whose `params` carry a 4,000-char value each:

```text
mode=readiness  workflow_params len=8000  interface len=603   longest line=308
mode=dryrun     workflow_params len=8000  interface len=7069  longest line=5486
                Workflow: line = '  Workflow: {"recipe":"custom","stepsJso...'
```

The dryrun tab is ~12× larger than the readiness tab for identical input, and a
single 5,486-char line consumes most of the 7,000-char whole-interface budget,
evicting the trace and issue rows that make the dryrun tab useful. Every rebuild
re-pays that cost, so the human rehearsing a dryrun sees a wall of JSON instead
of the step trace.

This is distinct from #451: that issue is about `resolved_params_json` being
echoed/persisted but *never rendered*, and its fix list only trims what is
stored. Fixing #451 leaves `:669-670` untouched. It is also distinct from #500
(request-field echoes in `csv_table`/`code_scan`/`code_gate`/`commit_message`) and
#538 (`code_outline`/`research_loop` `Mode:` lines) — neither names this app or
this field.

## Why it matters (vision link)

`VISION.md:24-25` — "context is rebuilt every turn, so **every wasted token in
`generate_interface()` is paid on EVERY turn**. Bloat is the enemy." `VISION.md:33`
— "Waste: verbose interfaces, untruncated listings, duplicate context." `VISION.md:22-23`
— a human must be able to step into the agent's shoes via the simulator; a dryrun
tab whose useful rows have been evicted by its own handoff blob is not
observable. The fix is a one-line app-local cap, preserving the extension-only
rule in `VISION.md:12-15`.

## Suggested fix

App-shaped; no `core/` or `apps/_lib/` edits.

1. In `apps/plan_rehearsal/handler.py:669-670`, apply the same bound readiness
   uses: `lines.append("  Workflow: " + _clean_str(r["workflow_params"], 300))`.
   Leave the full value in the execute result / tab params for a follow-up
   `execute`; bound only what is displayed.
2. Optionally align `_workflow_hint()` at `:178-184` with the declared `max_chars`
   so the stored handoff is not 8× its advertised cap (this is the storage half
   of #451 and can be left to that issue if the builder prefers one concern per
   commit).
3. Verify by observation, not assertion (agent.md rules 1–2): in
   `python -m cli_service.server -s`, open the app, execute `mode="dryrun"` with
   the 12-step repro above, and read the rebuilt tab. Confirm the `Workflow:`
   line is short with a visible `...` marker and that the `step n` trace rows are
   still readable. Run `python3 tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

