# [P1] `patch_apply` confirm gate uses raw `bool()`, so `"false"` / `"0"` authorize file writes

- Status: done
- Area: security
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `apps/patch_apply/handler.py:202` (`dry_run`), `:205` (`confirm`), `:274-276` (gate), `:283-290` (write loop)
  - `core/agent/runner.py:644-653` — `_do_execute` passes the model's `action` dict through uncoerced (only reserved keys stripped, `agent_id` injected)
  - `apps/_lib/` — no boolean coercion helper; `issues/181-shared-as-bool-param-coercion.md` lists twelve apps that define `_as_bool`, but `patch_apply` is **not** one of them

## Problem

The two safety flags are parsed with Python truthiness, not boolean coercion:

```python
# apps/patch_apply/handler.py:202,205
dry_run = bool(params.get("dry_run", True))
confirm = bool(params.get("confirm", False))
...
# :274-276
if not dry_run and not confirm:
    success = False
    error = "Confirm gate: set confirm=true (with dry_run=false) to write files."
...
# :283-290  (else branch)
with open(p["path"], "w", encoding="utf-8") as fh:
    fh.write("\n".join(p["lines"]))
```

`bool("false")`, `bool("0")`, `bool("no")`, `bool("off")` and `bool("[]")` are all `True`. There is no schema validation on the action dict: `core/agent/runner.py:646-653` only replaces reserved keys, and `AppHandler.execute` is abstract — the manifest's `"type": "boolean"` is documentation, not enforcement. So a small local model emitting string booleans (a first-class target per VISION.md:5-6) bypasses the gate:

```json
{"command":"execute","app_id":"patch_apply","action":{
   "diff":"--- a/f\n+++ b/f\n@@ ...","dry_run":false,"confirm":"false"}}
```

`dry_run = bool(False) = False`; `confirm = bool("false") = True`; the `:274` gate passes and every prepared file is rewritten. The inverse is just as wrong: `dry_run: ""` is falsy, silently turning a dry run into a real write, while `dry_run: "0"` is truthy but `dry_run: 0` is not — the same value changes meaning by JSON type.

#181 is about twelve apps that **do** define `_as_bool`; landing that shared helper alone would leave this app unchanged because it has no parser at all. #136 covers path containment on the same write path, not the confirmation gate.

## Why it matters (vision link)

VISION.md:27 "Safe by default: … confirmations honored"; VISION.md:31 names security lapses as a first-class audit area. A file-writing app whose explicit confirmation gate accepts the literal string `"false"` is not safe by default, and the human rehearsing in the simulator cannot see that the production agent will write anyway (VISION.md:22-23).

## Suggested fix

App-shaped, no frozen-core change:

1. In `apps/patch_apply/handler.py`, parse both flags strictly: reuse the shared `as_bool` helper once #181 lands, or add a local `_as_bool` meanwhile. Accept only an explicit true set (`true`, `1`, `yes`, `on`, boolean `True`) and an explicit false set (`false`, `0`, `no`, `off`, boolean `False`); map everything else to the safe default — `dry_run=True`, `confirm=False`.
2. Keep the gate unchanged in substance: a write still requires `confirm` explicitly true **and** `dry_run` explicitly false. Do not loosen it to "truthy means yes".
3. Observe via `python -m cli_service.server -s` with a small in-jail file: `confirm` values `"false"`, `"0"`, `"off"`, `0`, `false`, `null`, `{}` leave the file untouched; only `true` writes; `dry_run` remains a no-op for every spelling of false/truthy garbage. Confirm the rendered diff in the tab matches the write decision.

## Builder notes

Fixed on `build/test` (fix loop, newest-first). Added a strict local `_as_bool`
in `apps/patch_apply/handler.py` (no frozen-core, `apps/_lib/`, or other forbidden
path touched) and switched both `dry_run` and `confirm` off raw `bool()` to it.
Only explicit spellings (`true/1/yes/on`, `false/0/no/off`, Python bools, numeric
0/1) are honored; anything else falls back to the safe default — `dry_run=True`,
`confirm=False`. The write gate is unchanged in substance: a write still needs
`confirm` explicitly true and `dry_run` explicitly false. No helper existed in
gate-owned `apps/_lib/` (confirmed; see #181), so the parser stays local.

Observed through `sim_agent_service/simulator.py` `_dispatch` (open → execute):
`confirm` of `"false"`, `"0"`, `"off"`, `0`, `False`, `None`, `{}` all left
`note.txt` unchanged; only `True`, `"true"`, `1`, `"yes"` wrote. `dry_run=""`
fell back to `True` (no write), while `dry_run` of `"0"`/`0`/`"false"` with
`confirm=true` wrote as intended. Verification: `python3 tests/sim_observe.py`
exit 0; `python3 -m pytest tests/test_core_command_set_parity.py
tests/test_apps_file_search.py -q` → 21 passed, no new failures;
`tests/test_apps_patch_apply.py -q` → 3 passed. Note: #194 (highest open) was
skipped this run because its fix is entirely in frozen `api_service/` (the
issue's own unavoidable-core exception), which this loop may not edit.

