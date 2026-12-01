# [P1] `file_watch` reports phantom "added" entries when the baseline snapshot was truncated

- Status: done
- Area: waste
- Found: 2026-11-26 by cognithor-audit (app-usefulness auditor, relay A)
- App/core paths:
  - `apps/file_watch/handler.py:14` (`_MAX_RESULT_ENTRIES = 200`)
  - `apps/file_watch/handler.py:31-37` (`_bounded_snapshot`)
  - `apps/file_watch/handler.py:187-193` (asymmetric diff)
  - `apps/file_watch/handler.py:203-219` (result + truncation flags)
  - `apps/file_watch/handler.py:244-265` (interface renders the phantom names)
  - `apps/file_watch/handler.py:316-324` (`get_action_summary` echoes the capped count)
  - `apps/file_watch/manifest.py:36-40` (tells the agent to pass `snapshot` back)

## Problem

`execute_file_watch` bounds the snapshot it **returns** to the first 200 sorted
entries (`stored_snapshot`, `:187`), but diffs the caller's prior snapshot
against the **full** in-memory snapshot (`:189-193`):

```python
stored_snapshot, entry_count, snapshot_truncated = _bounded_snapshot(snapshot)
if isinstance(previous_snapshot, dict):
    previous_sample = _bounded_snapshot(previous_snapshot)[0]
    changes = _diff_snapshots(previous_sample, snapshot)   # bounded vs unbounded
```

The manifest instructs the agent to pass the returned (bounded) `snapshot` back
as `previous_snapshot` (`manifest.py:36-40`), so in normal use both sides should
be the same view. Instead, every entry beyond the 200-entry sample is treated as
`curr_keys - prev_keys` and reported as **added**, even when nothing on disk
changed. Reproduced on this box with the real handler, 260 unchanged files in a
temp dir, first execute then second with `previous_snapshot=first["snapshot"]`:

```text
BASELINE:  entry_count=260 stored_entry_count=200 snapshot_truncated=True compared=False has_changes=False
UNCHANGED: entry_count=260 compared=True has_changes=True change_counts={'added': 60, 'removed': 0, 'modified': 0}
           sample added names: f0200.txt, f0201.txt, ...
ONE NEW:   entry_count=261 compared=True has_changes=True change_counts={'added': 61, 'removed': 0, 'modified': 0}
```

The post-execute tab renders `+ added (50 of 61): f0200.txt, ...` and the
past-action summary says `50 change(s)` — all false. Measured context cost: 586
tokens with the phantom diff vs 517 with a correct "Changes: none" on the same
260-entry tab (**+69 tok/turn**, every turn until the tab is closed). The module
header at `handler.py:12-13` already claims "Diffing uses the same bounded view
on both sides so repeated watches stay stable"; the code contradicts it. This
is distinct from done #023 (which introduced bounding for storage), #046 (which
capped collection) and #097 (cycle-safe tab persistence): none of them address
the *asymmetry* between the two diff inputs. Issue #023's builder note even
records the symptom as a feature ("adding one file reported
`change_counts.added=61`") without noticing that 60 of those were phantoms.

## Why it matters (vision link)

VISION.md: "Lean and fast: context is rebuilt every turn, so every wasted token
in `generate_interface()` is paid on EVERY turn. Bloat is the enemy." Here the
waste is also **misinformation**: `has_changes=True` and a 61-name change list
on an unchanged directory push the agent to chase non-existent writes, costing
extra turns and eroding trust in app observations. A human driving the simulator
sees the same false list, breaking the "human can step into the agent's shoes"
contract.

## Suggested fix

One-session, app-shaped fix in `apps/file_watch/handler.py`, no core or
`apps/_lib/` change:

1. At `:189-193`, diff two bounded views: `changes = _diff_snapshots(previous_sample, stored_snapshot)`. Both sides then use the same deterministic sorted sample, matching the intent stated at `:12-13`. Keep `entry_count`, `change_counts` and the existing `snapshot_truncated`/`scan_truncated` flags so truncation stays observable.
2. If full-tree change detection is genuinely wanted instead, store a full out-of-context baseline in tab state and diff full-to-full while returning only a bounded sample — but that re-opens the #023/#015 persistence-budget tradeoff and is not the S-sized fix.
3. Add a regression case to `tests/test_apps_file_watch.py`: build >200 entries, execute baseline, execute again with `previous_snapshot=first["snapshot"]` and **no disk change**, assert `has_changes is False` and `change_counts == {"added": 0, "removed": 0, "modified": 0}`; then add one file and assert exactly one added.

Verify by observation: unchanged 260-file watch reports `Changes: none`, one-new-file watch reports `added: 1`, small watches behave as before, and `python3 tests/sim_observe.py` still exits 0.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

