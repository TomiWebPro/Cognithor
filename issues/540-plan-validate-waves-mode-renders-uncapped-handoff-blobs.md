# [P1] `plan_validate` waves mode renders paste-ready JSON handoffs verbatim — a 32k-char wall evicts the digest handoff every turn

- Status: done
- Area: waste
- Found: 2026-11-30 by cognithor-audit (run #issue-finder-2026-11-30)
- App/core paths:
  - `apps/plan_validate/handler.py:572-585` — waves-mode `workflow_params` and `digest_params` are built with a *multiplied* cap `_json_line(..., max_chars * 8)` (`max_chars` = 4,000 default / 20,000 hard max at `:30-31,619`), so each field reaches 32k–160k chars.
  - `apps/plan_validate/handler.py:746-749` — `Next (workflow): {r['workflow_params']}` and `Next (digest): {r['digest_params']}` are appended with **no per-field cap**; `success_lines()` has no `truncate_text` on either value.
  - `apps/plan_validate/handler.py:761` — the only backstop is a whole-interface `truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=12000)`, which caps total characters, never a single line's width.
  - `core/app/app_manager.py:1136,1144` — interface cache is cleared and every open tab re-rendered on each context build (twice per production turn, `core/agent/runner.py:139,224`).
  - `issues/451-plan-apps-multiplied-json-caps-persisted-unrendered.md:10-13,34-45,63-78` — nearest issue; explicitly classifies the rendered `workflow_params` as "compact", names only order-mode `ordered_steps`/`next_hint` (`:466-471`) and `plan_rehearsal.resolved_params_json`, never names `digest_params`, waves-mode `:572-585`, or render lines `:746-749`.

## Problem

`_run_waves()` deliberately builds paste-ready handoff payloads and allows them to
be eight times the declared `max_chars`:

```python
# apps/plan_validate/handler.py:572-585
workflow_params = _json_line({
    "recipe": "custom",
    "stepsJson": _json_line(wave1_steps, max_chars * 8),
}, max_chars * 8)
...
digest_params = _json_line({
    "tabs": [{"app_id": ..., "tab_label": ...} for l in wave1]
}, max_chars * 8)
```

`_json_line()` (`apps/plan_validate/handler.py:99-110`) does cap at the value it is
*given* — but the caller gives it `max_chars * 8`, so the cap is 32,000 chars at
the default and 160,000 at the hard max. Both blobs are then emitted raw into the
tab interface:

```python
# apps/plan_validate/handler.py:746-749
if r.get("workflow_params"):
    lines.append(f"  Next (workflow): {r['workflow_params']}")
if r.get("digest_params"):
    lines.append(f"  Next (digest): {r['digest_params']}")
```

Measured read-only against this checkout with 12 independent steps whose `params`
carry a 4,000-char value each (`execute_plan_validate(mode="waves", steps=...)`):

```text
step_count=12 wave_count=1 ready=True
workflow_params len = 32017
digest_params   len = 528
interface len   = 12070, longest line = 11805
"Next (digest):" rendered? False
interface tail: '...xxxx\n... [truncated] (20777 more chars)\n... [truncated output: 9 lines, 32761 chars total]'
```

The workflow blob is appended *before* the digest blob, so the whole-interface
12,000-char cap always cuts in the middle of `workflow_params`: `digest_params`
— the compact handoff a human actually needs to drive the next step — is never
rendered at all, and the tab ends mid-JSON with a truncated marker. The observer
sees ~12,000 chars (~3k tokens) of unreadable repeated `x` instead of the wave
plan, and pays that cost on every rebuild. `shape` and `order` mode do not have
this problem with these two fields; it is specific to waves mode.

## Why it matters (vision link)

`VISION.md:24-25` — "context is rebuilt every turn, so **every wasted token in
`generate_interface()` is paid on EVERY turn**. Bloat is the enemy." `VISION.md:33`
— "Waste: verbose interfaces, untruncated listings, duplicate context"; a
multiplied cap whose output is then re-emitted whole is exactly that. `VISION.md:22-23`
requires a human to step into the agent's shoes through the simulator — a tab
whose useful handoff is evicted by its own paste-ready JSON is not observable.
The fix is app-local, so it preserves `VISION.md:12-15` extension-only growth.

## Suggested fix

App-shaped; no `core/` or `apps/_lib/` edits.

1. In `apps/plan_validate/handler.py:572-585`, stop multiplying the advertised
   cap: build `workflow_params` and `digest_params` with a fixed ~2–4 KB bound
   (use `max_chars` itself, not `max_chars * 8`).
2. In `success_lines()` at `:746-749`, run each value through
   `truncate_text(..., max_chars=300, marker="...")` before appending, the same
   way readiness mode of `plan_rehearsal` caps its handoff at `:657-659`. Keep the
   full blob in the execute result / tab params for a follow-up `execute` — bound
   only what is displayed.
3. Verify by observation, not assertion (agent.md rules 1–2): in
   `python -m cli_service.server -s`, open this app, execute the waves repro
   above, then read the rebuilt tab with your own eyes. Confirm both `Next
   (workflow):` and `Next (digest):` lines are short, readable, carry a `...`
   marker when cut, and that the wave list above them is still visible. Run
   `python3 tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

