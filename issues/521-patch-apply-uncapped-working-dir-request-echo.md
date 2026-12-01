# [P2] patch_apply re-renders an uncapped, model-supplied `working_dir` every turn

- Status: done
- Area: waste
- Found: 2026-11-29 by cognithor-audit (run #issue-finder-2026-11-29)
- App/core paths:
  - `apps/patch_apply/handler.py:395-402` — `working_dir` is copied verbatim into `request_lines`
  - `apps/patch_apply/handler.py:385-388` — `_cap_lines` caps by *line count* only, not line width
  - `apps/patch_apply/handler.py:433` — `return join_lines(_cap_lines(rendered.splitlines()))`: no `max_chars` cap anywhere in the render (contrast siblings that pass `truncate_lines(..., max_chars=...)`)
  - `core/app/app_manager.py:1335-1338` — `update_tab_params` merges old + new params, so a `working_dir` supplied at open time survives the execute's `_update_tabs` (which writes only `result`/`agent_id` at `handler.py:444-450`) and is re-rendered on every subsequent context rebuild
  - `core/agent/command_input.py:253-269` — `RESERVED_ACTION_KEYS` is only `{agent_id, _tab_label, _app_config}`, so `strip_reserved_action_keys` keeps `working_dir`

## Problem

`generate_patch_apply_interface()` echoes the caller-supplied `working_dir`
string into the tab with no length bound:

```python
# apps/patch_apply/handler.py:396-400
diff = params.get("diff") or ""
working_dir = params.get("working_dir") or ""
request_lines: list[str] = []
if working_dir:
    request_lines.append(f"  Working dir: {working_dir}")
```

The only render guard is `_cap_lines(..., limit=_INTERFACE_LINES)`, which
truncates *how many* lines are shown, never how wide one line is. A single
model-controlled `working_dir` value therefore passes through untouched.
Measured on this checkout by calling `generate_patch_apply_interface({"working_dir": "A"*N})`:

| `working_dir` length | rendered chars | longest line |
|---:|---:|---:|
| 80 | 203 | 95 |
| 2,000 | 2,123 | 2,015 |
| 20,000 | 20,123 | 20,015 |

The `diff` field is deliberately shown only as `Diff: N chars supplied`
(`handler.py:402`), but `working_dir` — an equally model-supplied string — is
rendered in full. Because `update_tab_params` merges params
(`app_manager.py:1335-1338`) and `working_dir` is not a reserved key, the value
set when the tab is opened persists after execute and is paid again on **every**
context rebuild. A prompt injection can open several such tabs, and 20 KB of
single-line text stays well below the ~32,000-char compaction threshold, so no
global safety net engages.

The `patch_apply` request-echo family issues (#274/#295/#470/#473/#500 and the
per-app #390/#416/#494/#496/#308/#321) name disjoint app sets; none names
`patch_apply`. Its two open issues (#435 ×2) are functional bugs (diff dropped
on re-paste; error tab hides failed files); one suggests *persisting*
`working_dir` but never mentions the render/echo path — if applied as written it
would make this bloat permanent.

## Why it matters (vision link)

`VISION.md:24-25` — "every wasted token in `generate_interface()` is paid on
EVERY turn. Bloat is the enemy." `VISION.md:33` — "verbose interfaces,
untruncated listings, duplicate context." A 20 KB line re-rendered every turn
is exactly the waste the vision flags, and it fits the established single-field
request-echo precedent filed as #390 (P2).

## Suggested fix

App-shaped, inside `apps/patch_apply/handler.py` only; no core or `apps/_lib/`
edit.

1. At `handler.py:399-400`, bound `working_dir` before appending, e.g. use
   `apps/_lib/output.py::truncate_text(working_dir, max_chars=...)` (a modest
   cap such as 200–400 chars is enough for a path) so one field cannot dominate
   the tab. Keep the `Diff: N chars supplied` style — show the working dir's
   length, not its full text, when it exceeds the cap.
2. At `handler.py:433`, pass an explicit `max_chars` to the final render (via
   `truncate_lines(..., max_chars=...)`) so the whole interface — header,
   request lines, and result rows — is bounded regardless of any single field.
   Do not change the path guard, confirm gate, or execute caps.
3. Verify by observation in `python -m cli_service.server -s`: open a labeled
   `patch_apply` tab with a very long `working_dir`, confirm the tab renders a
   capped value with an explicit truncation marker, and confirm the cap holds on
   a second context rebuild after an execute. Run
   `python3 -m pytest tests/test_apps_patch_apply.py -q`.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

