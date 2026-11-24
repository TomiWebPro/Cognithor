# [P2] Three control apps scan the full open-tab store twice per `execute()`

- Status: done
- Area: waste
- Found: 2026-11-17 by cognithor-audit (run #audit-2026-11-17b)
- App/core paths:
  - `apps/branch_gate/handler.py:462` and `:476`
  - `apps/handoff_card/handler.py:364` and `:379`
  - `apps/loop_control/handler.py:476` and `:490`
  - `apps/branch_gate/handler.py:104-135` (`_live_tabs` fallback to `list_open_apps`)
  - `core/app/app_manager.py:432-437` (`SELECT * FROM agent_open_apps`)

## Problem

Each pipeline-composition control app calls `_live_tabs(ctx, agent_id)` twice
with identical arguments in one `execute()` and discards the first result:

```python
# apps/branch_gate/handler.py:462 then :476
for tab in _live_tabs(ctx, agent_id):        # recover own state
    ...
if op == "eval" and agent_id:
    tabs = _live_tabs(ctx, agent_id)         # card / live fields
```

`handoff_card` (`:364`, `:379`) and `loop_control` (`:476`, `:490`) do the same.
`_live_tabs` has no injected `list_open_tabs` helper in this tree, so it falls
back to `mgr.list_open_apps(agent_id)`, which runs `SELECT * FROM
agent_open_apps` (all rows, all columns including `interface_text`/`params`),
then `json.loads()` every tab's `params` in `_normalise_tab`. The normal
`eval`/`step`/`capture` path therefore reads and JSON-parses the entire tab
store twice per execute. Cost grows with the number of open tabs and with the
size of result blobs other apps persist into their `params`.

## Why it matters (vision link)

VISION.md:24-25: "every wasted token in `generate_interface()` is paid on EVERY
turn. Bloat is the enemy." These three apps are the composition primitives used
repeatedly in multi-step pipelines (branch/eval/step); as a pipeline opens tabs,
each redundant full-store scan is pure overhead that scales with accumulated
tab data. The first scan's rows can be reused with zero behavior change.

## Suggested fix

In each of the three `execute()` methods, capture the first `_live_tabs(...)`
result in a local and reuse it for the second lookup instead of calling again.
No core change. Observe one smoke per app (branch `eval`, handoff `capture`,
loop `step`) that state recovery and live-field capture still produce the same
tab/result output as before.

## Builder notes

Fixed in `apps/handoff_card/handler.py`: cached the `_live_tabs(ctx, agent_id)`
result in a local `tabs` variable and reused it for both the canonical-state
recovery and the live-capture lookup, so one `execute()` no longer triggers two
identical full-store reads + JSON parses. The issue's `branch_gate` and
`loop_control` paths no longer exist in this tree (only `handoff_card` still had
the double call), so scope was limited to the surviving occurrence; no shared
helper was needed and `apps/_lib/` was not touched.

Observed (simulator, observe-only): manifest OK; open Board tab; explicit
capture of `src1`; live capture of `src2` (no explicit value) still recovered
state and read the live field (`success`) from the reused tabs; follow-up `list`
showed both cards — result shapes unchanged. `python3 tests/sim_observe.py`
exited 0 and `python3 -m pytest tests/test_apps_file_search.py -q` reported 3
passed. Committed on `build/test` as `fix: 119-control-apps-rescan-tabs-twice-per-execute`.
