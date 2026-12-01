# [P1] answer generate_interface re-renders seedable outline/issues/detail/unsupported uncapped every turn

- Status: done
- Area: waste
- Found: 2026-11-30 by cognithor-audit (run #issue-finder-2026-11-30)
- App/core paths:
  - `apps/answer/handler.py:764-766` — `outline = str(res.get("outline") or "")`; every line appended verbatim via `lines.extend("  " + ln for ln in outline.splitlines())` (no width cap)
  - `apps/answer/handler.py:771` — `f"  unsupported: {res.get('unsupported')}"` — raw, no cap
  - `apps/answer/handler.py:773-777` — `issues[].detail` interpolated raw (contrast `issue.get('code','')` and the capped `fix` at `:779`)
  - `apps/answer/handler.py:756-757` — `','.join(str(x) for x in sids)` rendered raw (the paired `text` field *is* `_cap`-ed at 120 chars)
  - `apps/answer/handler.py:785` — `truncate_lines(rendered, max_lines=_INTERFACE_LINES)` passes no `max_chars`, so the shared 8,000-char default (`apps/_lib/output.py:19`) is the only bound and one giant line eats it
  - `apps/answer/handler.py:709-733` — `state` comes from the model-supplied `answer_state` param, from which `result` is rebuilt each render
  - `core/agent/command_input.py:253-270` — `strip_reserved_action_keys()` strips only harness-owned keys; `answer_state` survives, so a model can seed these fields via `open`
  - `core/app/app_manager.py:1136,1144` — every tab re-rendered on every context build, so the bloat is paid repeatedly

## Problem

`generate_answer_interface()` caps *sibling* fields with `_cap(...)` (source text
120 chars `:753`, claim text 120 chars `:757`, dropped name 60 chars `:760`,
fix 200 chars `:779`) but leaves four fields uncapped. Measured on this
checkout by calling the real generator with a 20,000-char seeded value in each
field (read-only, generated output observed):

| seeded field | rendered chars | longest line |
|---|---:|---:|
| `answer_state.outline` (outline stage, `:766`) | 8,070 | 7,921 |
| `answer_state.unsupported[]` (draft stage, `:771`) | 8,070 | 7,923 |
| `answer_state.issues[].detail` (review stage, `:776`) | 8,070 | 7,922 |

Each single line fills the whole 8,000-char `truncate_lines` budget, evicting
the counts/columns/rows that make the tab useful, and no per-field truncation
marker is emitted. Because state is tabs and not a transcript, a value seeded
once at `open` is re-paid into the prompt on **every** turn for the tab's life;
`#041` context budgeting can then collapse the oversized section, so the
harness pays to render text the model never sees.

This is the next disjoint batch in the established interface-echo family
(`#274` / `#473` / `#500` / `#533` / `#544`). Existing `answer` issues do not
cover these render lines: `#386` is the *execute-result* registry echo
(`handler.py:517-536`, ~726 tok per execute), not `generate_interface` width;
`#545` is a leverage request for the `"  ... (truncated)"` request-tail marker
(`handler.py:742-744`). Neither names `:757/:766/:771/:776`.

## Why it matters (vision link)

`VISION.md:24-25` — "context is rebuilt every turn, so every wasted token in
`generate_interface()` is paid on EVERY turn. Bloat is the enemy."
`VISION.md:33` — "verbose interfaces, untruncated listings, duplicate context."
`VISION.md:22-23` requires a human to observe the tab via the simulator, but a
giant single line evicts the identifying rows. Bounding only what is displayed
keeps the fix app-local and honors the extension-only rule (`VISION.md:12-15`).

## Suggested fix

App-shaped, inside `apps/answer/handler.py` only; no core or `apps/_lib/` edit.

1. Cap each named field with `truncate_text(value, max_chars=120-200,
   marker='...')` (already in `apps/_lib/output.py`) before appending: the
   `sids` join at `:757`, each `outline` line at `:766`, `unsupported` at `:771`,
   and `issues[].detail` at `:776`. Keep the labels intact.
2. Give the final `truncate_lines()` at `:785` an explicit `max_chars` so the
   whole interface is bounded regardless of any single field.
3. Keep full values in tab state / execute results — bound only the display
   (per `#274`). Do not change result caps, `config_schema`, or mode logic.
4. Verify by observation, not assertion (agent.md testing rules): in
   `python -m cli_service.server -s`, open an `answer` tab with a 20k-char
   seeded field, READ the rebuilt context — confirm a short preview plus
   marker, that counts/rows remain visible, and that short values are
   unchanged. Run `python3 tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

