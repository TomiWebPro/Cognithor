# [P1] `plan_rehearsal` / `plan_validate` multiply `max_chars` into giant unrendered JSON blobs that are echoed and persisted in tab params every turn

- Status: done
- Area: waste
- Found: 2026-11-27 by cognithor-audit (run #audit-2026-11-27-issue-finder)
- App/core paths:
  - `apps/plan_rehearsal/handler.py:35,39` — `_HARD_MAX_STEPS = 40`, `_HARD_MAX_CHARS = 20000`
  - `apps/plan_rehearsal/handler.py:290` — `resolved_params_json` capped at `max_chars * len(steps)` (up to **800,000** chars)
  - `apps/plan_rehearsal/handler.py:736-742` — whole result copied into `_update_tabs` `params` via `stored = {k: v ...}`
  - `apps/plan_rehearsal/handler.py:644-683` — interface renders only `report`, `rows[:20]`, one forward ref and `workflow_params`; `resolved_params_json` is **never rendered**
  - `apps/plan_validate/handler.py:466-471` — `full = _json_line(ordered_list, max_chars * 12)` and `next_hint` (up to **240,000** chars)
  - `apps/plan_validate/handler.py:503-509` — those blobs are fields of the execute result
  - `apps/plan_validate/handler.py:803-804` — same whole-result `_update_tabs` persistence
  - `core/app/app_manager.py:589-620` — `_interface_render_key` `json.dumps` + `sha256` of the full params dict on every render

## Problem

Both planning apps defeat their own declared `maxChars` cap with a multiplier,
then pay for the oversized result three times: echo it in the execute result,
persist it into tab params, and re-serialize + hash + reload it on every context
rebuild — even though the tab interface never renders it.

`apps/plan_rehearsal/handler.py:290`:

```python
"resolved_params_json": _json_line(resolved_map, max(max_chars * len(steps), 600)),
```

`max_chars` clamps to 20,000 (`:39`) and `len(steps)` to 40 (`:35`), so a single
field can reach ~800 KB (48 KB at the 4,000 default). A grep for
`resolved_params_json` in that file returns only line 290 — it is produced,
returned and stored, but never drawn in `success_lines()` (`:644-683`).

`apps/plan_validate/handler.py:466-471` has the same shape:

```python
full = _json_line(ordered_list, max_chars * 12)
...
ordered_steps = full
next_hint = ... _json_line({"steps": ordered_list}, max_chars * 12)
```

`ordered_steps` / `next_hint` land in the returned dict at `:503-509` and are
copied wholesale into tab params at `:803-804`, while the interface only shows
the compact `report` / `rows` / `moves` fields.

The stored blobs are then included in `_interface_render_key`'s
`json.dumps(payload, sort_keys=True)` + `sha256` on every render
(`core/app/app_manager.py:589-620`) and re-read from SQLite with the full param
dict per turn. Open #302 files this exact "persist a large working blob for a
small preview" class for `data_join` / `data_profile` / `csv_table` only;
neither planning app is covered, and unlike an "undeclared config" issue this is
a *multiplier that breaks an advertised cap*.

## Why it matters (vision link)

`VISION.md:24-25` — "every wasted token in `generate_interface()` is paid on
EVERY turn" — and `VISION.md:33` — "verbose interfaces, untruncated listings,
duplicate context." A capped field that is multiplied to 800 KB, echoed, and
re-hashed forever while never being displayed is exactly the duplicate,
unrendered context bloat the vision calls the enemy.

## Suggested fix

App-shaped, no core edits. In both handlers:

1. Replace `max_chars * N` caps for `resolved_params_json`, `steps_json`,
   `ordered_steps` and `next_hint` with a fixed ~2–4 KB bound (independent of
   step count), so the advertised `max_chars` is actually honored.
2. At the `_update_tabs` sites (`plan_rehearsal/handler.py:739-741`,
   `plan_validate/handler.py:803-804`), persist only the projection the tab
   renders (report/rows/moves/hints/workflow_params). Keep full detail in the
   execute result only if a follow-up execute truly needs it; otherwise drop it.
3. Verify by observation: in `python -m cli_service.server -s`, open each app
   with 40 steps and `max_chars=20000`, execute, then read the rebuilt tab and
   the stored `params` via `ctx.list_open_tabs()`. The interface must stay
   compact and no multi-hundred-KB JSON string should appear in either the tab
   text or the persisted params. Run `tests/sim_observe.py` and read the output.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

