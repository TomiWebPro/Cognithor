# Proposal: `edit_plan` (dev)

Status: accepted by gate (2026-11-18) — built by dept/dev (commit 79bf2d4) and merged to main by gate (2026-11-18); live in `apps/edit_plan/`, queued in `queues/dev.md` and `BATCH-QUEUE.md`. See `proposals/README.md`.

## Purpose (the weakness)
The coding loop has good *point* tools — locate, gate, edit, test — but no
**ordered, resumable pre-edit plan**:

1. **Each tool emits a hint, nobody sequences them.** `change_impact` returns a
   `focus_hint` + `audit_params`, `call_site_audit` classifies callers,
   `test_selector` returns a `command_hint`, and `patch_apply` needs a reviewed
   diff. The agent must mentally order "read definition → change signature →
   fix callers/importers/tests → run selected tests" every time, then re-derive
   it next turn because context is rebuilt from `generate_interface()` (VISION.md
   lens #3, waste).
2. **Multi-file edits go half-done.** With callers and importers spread across
   the tree, the agent edits the definition, forgets an importer, and discovers
   it at `test_report`/`traceback_explain` time — after budget is spent.
3. **No resumable progress.** `run_checkpoint` (media) is generic and does not
   know coding steps; there is no coding-specific "which edit am I on, which are
   done" board an agent or a human stepping through the simulator can read.
4. **No hand-off back into the gate.** Even when the plan is held in the head,
   the `read_from_file` / `patch_apply` / `test_selector` params are retyped from
   scratch at each step.

`edit_plan` is a deterministic, read-only **pre-edit change-plan assembler** for
the coding loop: from a `change_impact` briefing (definition, refs, importers,
tests, risk, hints), an optional `call_site_audit` result and optional changed
paths, build a capped, ordered step list (`read definition → edit definition →
update each call site/importer/test → verify with test_selector`), each step
carrying a ready-to-paste param sketch for the tool that performs it; hold the
list in tab state with `complete`/`reorder` so it survives context rebuilds, and
emit a `next` step plus a `plan_validate`-shaped overview. Stdlib `json`/`re`,
tab-state, no I/O, fully human-observable in the simulator. Distinct from
`change_impact` (briefing, no plan), `call_site_audit` (single-signature check),
`test_selector` (one command hint) and `plan_validate`/`plan_dryrun` (app step
lists, not code edits). No new shared helper.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "edit_plan",
    "name": "Edit Plan",
    "description": (
        "Deterministic pre-edit change-plan assembler for the coding loop: turn "
        "a change_impact briefing (plus optional call-site audit and changed "
        "paths) into a capped, ordered, resumable step list whose rows carry "
        "ready-to-paste read/edit/verify params and a next step. Stdlib, "
        "tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🗺️",
    "parameters": [
        {"name": "op", "type": "string", "description": "build|add|reorder|complete|list|get|clear (default build). build regenerates from inputs.", "required": False, "default": "build", "enum": ["build", "add", "reorder", "complete", "list", "get", "clear"]},
        {"name": "target", "type": "string", "description": "Target symbol/module name (echoed from change_impact).", "required": False, "default": ""},
        {"name": "strategy", "type": "string", "description": "signature|rename|delete|behavior — sets the edit action wording (default signature).", "required": False, "default": "signature", "enum": ["signature", "rename", "delete", "behavior"]},
        {"name": "impact_json", "type": "string", "description": "JSON change_impact briefing {definition, refs, importers, tests, risk, focus_hint, audit_params}.", "required": False, "default": "{}"},
        {"name": "call_sites_json", "type": "string", "description": "Optional JSON call_site_audit result used to refine caller steps.", "required": False, "default": "{}"},
        {"name": "changed_paths", "type": "string", "description": "Optional JSON list of changed paths (git diff --name-only / test_selector) for the verify step.", "required": False, "default": "[]"},
        {"name": "steps_json", "type": "string", "description": "JSON step list for op=add/reorder (explicit rows).", "required": False, "default": "[]"},
        {"name": "id", "type": "string", "description": "Step id for op=get/complete.", "required": False, "default": ""},
        {"name": "steps_state", "type": "string", "description": "Capped JSON seed/transplant of the step registry; wins over tab state when supplied.", "required": False},
        {"name": "max_steps", "type": "integer", "description": "Max steps retained (1-80, default 40).", "required": False, "default": 40},
        {"name": "max_chars", "type": "integer", "description": "Per param/reason char cap (1-1000, default 260).", "required": False, "default": 260},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the plan built or the registry op applied (empty plan is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "target", "type": "string", "description": "Target as resolved.", "required": False},
        {"name": "step_count", "type": "integer", "description": "Steps in the plan (capped).", "required": False},
        {"name": "done_count", "type": "integer", "description": "Steps marked done.", "required": False},
        {"name": "remaining", "type": "integer", "description": "Steps not done.", "required": False},
        {"name": "steps", "type": "list", "description": "Capped [{id, order, kind, file, line, action, why, params, verify, done}] rows in execution order.", "required": False},
        {"name": "next", "type": "dict", "description": "First incomplete step's {id, action, params} (empty when all done).", "required": False},
        {"name": "verify_params", "type": "dict", "description": "Ready-to-paste test_selector params {op:'map', paths:[...]} using changed_paths or derived files.", "required": False},
        {"name": "hint", "type": "string", "description": "Ready-to-paste change_impact params when impact_json was empty (empty otherwise).", "required": False},
        {"name": "overview", "type": "string", "description": "One-line plan_validate-shaped overview (step count, target, risk).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when steps/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, unknown op/id or a non-object briefing.", "required": False},
    ],
    "config_schema": [
        {"name": "strategy", "type": "string", "label": "Strategy", "description": "Edit action wording: signature|rename|delete|behavior.", "required": False, "default": "signature"},
        {"name": "max_steps", "type": "integer", "label": "Max Steps", "description": "Maximum steps retained (1-80).", "required": False, "default": 40},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per param/reason char cap (1-1000).", "required": False, "default": 260},
    ],
}
```

## Handler plan (`handler.py`)
- Class `EditPlanHandler(AppHandler)`; imports only
   `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
   No cross-app imports, no core edits, no file/shell/network I/O, no writes to
   other tabs — it only consumes and emits param sketches.
- **State:** the step registry is echoed into this app's own tab via
   `_update_tabs` (tab-authoritative — no new #115 global). `steps_state` wins
   for seed/transplant; `op=clear` resets. Harness keys trusted/injected (#107);
   caps via `ctx.get_app_config` with an in-action fallback.
- **Input:** `impact_json`, `call_sites_json`, `changed_paths` and `steps_json`
   must each parse to their declared JSON shape; malformed JSON or a non-object
   briefing is a clean `success=False` error. All path/text values are
   char-capped; `changed_paths` is a capped string list.
- **Build (the core):** derive ordered steps from the briefing:
   1. `read_def` — `{"kind":"read","file":<definition.file>,"line":<line>,
      "params":{"file":...,"line":...}}` for `read_from_file`, using
      `definition` / `focus_hint`.
   2. `edit_def` — `{"kind":"edit","action":<strategy-specific>,"file":...,
      "params":{"op":"patch","file":...}}` sketch for `patch_apply`/`edit_file`.
   3. one `call_<n>` step per `refs` row and one `import_<n>` step per
      `importers` row, each `{kind, file, line, params:{file, line}}` for
      `read_from_file`, refined by `call_sites_json` when present (a caller
      already classified `safe` is marked `why` and kept but not re-prioritized).
   4. one `test_<n>` step per `tests` row (same read sketch).
   5. `verify` — `{"kind":"verify","params":<test_selector map params>}`.
   Steps are capped at `max_steps`; ids are deterministic (`read_def`, `edit_def`,
   `call_1`, ...). `next` is the first incomplete step. `hint` is a
   ready-to-paste `change_impact` params sketch when `impact_json` was empty.
- **Registry ops:** `add` appends capped explicit rows; `reorder` takes a JSON
   list of ids in the new order; `complete` marks one id done (idempotent);
   `list`/`get` are read-only. Ops never duplicate ids and never exceed caps.
- **generate_interface:** `interface.build_interface` — header
   `[edit_plan] (label)`, `Target: <target>  Steps: <done>/<count>  Remaining: <r>
   Risk: <risk>`, capped `[ ] <id> <action> — <why>` rows and a
   `Next: <next.params>` hint via `output.truncate_lines` (~50 lines). Empty
   hint: `execute with {"op":"build","target":"process_order","impact_json":"{...}"}`.
- **get_action_summary:** `edit_plan: target=<target> steps=<done>/<count> next=<id>`.
- **Safety:** deterministic, read-only, stdlib only (`json`/`re`); no I/O, no
   writes, no execution, no network, no secrets (all values char-capped and
   echoed only into capped sketches). Bounded steps/chars; never mutates a tab
   other than its own. No new shared helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `edit_plan`.
2. `{"open_app":"edit_plan","params":{}}` → READ header + "Not executed yet"
   hint.
3. `{"op":"build","target":"process_order","impact_json":"{\"definition\":{\"file\":\"apps/order.py\",\"line\":12},\"refs\":[{\"file\":\"apps/api.py\",\"line\":30},{\"file\":\"apps/cli.py\",\"line\":8}],\"importers\":[{\"file\":\"apps/sched.py\"}],\"tests\":[{\"file\":\"tests/test_order.py\",\"line\":5}],\"risk\":\"high\",\"focus_hint\":{\"file\":\"apps/order.py\",\"line\":12}}","changed_paths":"[\"apps/order.py\"]"}` →
   READ ordered `steps` (`read_def`, `edit_def`, `call_1`, `call_2`, `import_1`,
   `test_1`, `verify`), `step_count`, `next=read_def`, and `verify_params`.
4. Paste `next.params` into `read_from_file` and the `edit_def` sketch into
   `patch_apply` → READ the definition file and the edit (hand-off checks).
5. `{"op":"complete","id":"read_def"}` → READ `done_count=1`, `next=edit_def`;
   repeat through the list → READ `remaining=0`, empty `next`.
6. `{"op":"reorder","steps_json":"[\"edit_def\",\"read_def\",...]"}` → READ the
   new `order` values; `{"op":"add","steps_json":"[...]"}` → READ an appended
   capped row; `{"op":"get","id":"call_1"}` → READ that row only.
7. Supply `call_sites_json` with a `safe`-classified caller → READ its step's
   `why` note and unchanged order.
8. `{"op":"build","target":"process_order"}` with no `impact_json` → READ an
   empty plan plus a ready-to-paste `hint` for `change_impact`.
9. `{"impact_json":"not json"}`, `{"op":"bogus"}`, `{"op":"complete","id":"nope"}` →
   READ clean `success=False` errors with state unchanged.
10. `{"max_steps":2}` / `{"max_chars":40}` on the wider briefing → READ
    `truncated=true` and capped rows; `{"op":"clear"}` → header reset.
11. `{"list_tabs":true}` → confirm `_update_tabs` kept a single plan tab;
    `{"close_tab":"<id>"}` → close loop.

## Owning dept: **dev**
Rationale: it is the missing pre-edit sequencer of the coding loop, beside
`change_impact` (briefing), `call_site_audit` (single-signature check),
`test_selector` (one command hint) and `plan_validate`/`plan_dryrun` (app step
lists) — deterministic stdlib, tab-state, no I/O, no new shared helper. Queue
rank: **first in the dev queue** — dev is fully built/idle (last build
`change_impact`), `test_selector` is gate-accepted but unbuilt, and every dev app
either locates, authors, tests or gates a single step; nothing orders the whole
edit, so multi-file changes go half-done and the plan is rebuilt from scratch on
every turn. This app consumes the hints those tools already emit and hands
concrete params back to `read_from_file`/`patch_apply`/`test_selector`, so the
existing tools chain instead of overlapping. Distinct from `change_impact` (no
plan) and media's `plan_validate` (app lists, not code edits). Proposed by ideate
2026-11-18; pending gate acceptance / not built.
