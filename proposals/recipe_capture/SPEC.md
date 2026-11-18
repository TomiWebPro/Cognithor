# Proposal: `recipe_capture` (media)

Status: accepted by gate (2026-11-18) — built by dept/media (commit 95e9ed8; media-check #6715 3/3 PASS) and merged to main by gate (2026-11-18, merge 65c1586); live in `apps/recipe_capture/`, checked off in `BATCH-QUEUE.md` and listed in README. See `proposals/README.md`.

## Purpose (the weakness)
"Composing existing apps" is where agents are weakest. The compose stack can
now select apps (`capability_match`), order and validate a plan (`step_orderer`,
`parallel_planner`, `plan_validate`, `plan_dryrun`), bind and check each step
(`param_bridge`, `step_check`), fan out and collect (`workflow`, `stage_digest`,
`data_join`), govern the run (`run_log`, `run_budget`, `failure_recovery`,
`goal_gate`) and remember app I/O shapes (`contract_ledger`, `contract_diff`).
What it cannot do is **turn a run that worked into a recipe it can reuse**:

1. **A successful run is thrown away.** `run_log` records the ordered
   step→app→status trace and `goal_gate` says the goal was met, but neither
   emits a `recipe_book`-shaped step list. The next time the agent needs the
   same composed behaviour, it re-derives the recipe from memory — and because
   context is rebuilt every turn, it re-derives it on *every* turn
   (VISION.md lens #3 — every wasted token is paid EVERY turn).
2. **The parameters that made it work are lost.** `handoff_card` stores the
   named values passed between steps and `contract_ledger` records the shapes,
   but nothing maps "this step's literal param came from that earlier step's
   result" into the `{{label.field}}` tokens `workflow`/`plan_validate`
   understand. So even a recalled recipe is re-wired by hand and breaks at
   step 4 with partial staged tabs — the exact failure this stack exists to
   prevent.
3. **No human-inspectable capture.** A person stepping into the simulator sees
   the run trace and the saved recipes but no "this run → this reusable
   recipe, these tokens, these gaps" view to approve before saving.

`recipe_capture` is a deterministic, read-only **run → recipe synthesizer**:
from a `run_log` report (plus optional `handoff_card` values and a
`contract_ledger` snapshot), build a capped `recipe_book`-shaped step list,
tokenize params that are observed to come from an earlier step into
`{{<label>.<field>}}` references, report `gaps` for steps whose params cannot
be recovered, and emit ready-to-paste `recipe_book.save` and `plan_validate`
params. It deliberately does not run anything, writes only its own tab, and is
distinct from `run_log` (trace, not recipe), `recipe_book` (storage, not
capture) and `contract_ledger` (I/O shapes, not a concrete run).

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "recipe_capture",
    "name": "Recipe Capture",
    "description": (
        "Read-only compose-loop run-to-recipe synthesizer: from a run_log "
        "report (+ optional handoff values / contract ledger) emit a "
        "recipe_book-shaped step list with {{label.field}} tokens, gaps and "
        "ready-to-paste recipe_book.save / plan_validate params. No I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "📼",
    "parameters": [
        {"name": "op", "type": "string", "description": "capture|clear (default capture).", "required": False, "default": "capture", "enum": ["capture", "clear"]},
        {"name": "run_json", "type": "object", "description": "run_log report or JSON string: {steps:[{step,app_id,status,summary,tab_ref}], goal?, status?}.", "required": False},
        {"name": "handoff_json", "type": "object", "description": "Optional handoff_card values {name: value} used to recover/tokenize params.", "required": False},
        {"name": "contract_json", "type": "object", "description": "Optional contract_ledger shape map {app_id: {accepts:[...], produces:[...]}}.", "required": False},
        {"name": "name", "type": "string", "description": "Recipe name for the ready-to-paste recipe_book.save params.", "required": False, "default": "captured"},
        {"name": "title", "type": "string", "description": "Human-readable recipe title.", "required": False},
        {"name": "param_mode", "type": "string", "description": "tokenize|literal|both (default tokenize): how recovered params are emitted.", "required": False, "default": "tokenize", "enum": ["tokenize", "literal", "both"]},
        {"name": "only_ok", "type": "boolean", "description": "Only include run steps with status ok (default true).", "required": False, "default": True},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a run report was parsed (a gapped recipe is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "name", "type": "string", "description": "Recipe name used in the hand-off.", "required": False},
        {"name": "title", "type": "string", "description": "Recipe title used in the hand-off.", "required": False},
        {"name": "step_count", "type": "integer", "description": "Steps in the captured recipe.", "required": False},
        {"name": "token_count", "type": "integer", "description": "Number of {{label.field}} tokens created.", "required": False},
        {"name": "steps", "type": "list", "description": "Capped [{app_id, tab_label, params, source}] recipe steps.", "required": False},
        {"name": "tokens", "type": "list", "description": "Capped [{token, from_step, field}] rows created.", "required": False},
        {"name": "gaps", "type": "list", "description": "Capped [{step, app_id, reason, hint}] steps with unrecovered params.", "required": False},
        {"name": "recipe_json", "type": "string", "description": "Capped recipe_book-shaped JSON of the steps.", "required": False},
        {"name": "recipe_params", "type": "string", "description": "Ready-to-paste recipe_book.save params {op:'save',name,title,steps}.", "required": False},
        {"name": "validate_params", "type": "string", "description": "Ready-to-paste plan_validate params carrying the captured steps.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when steps/tokens/gaps/text were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed run_json, empty name or no usable steps.", "required": False},
    ],
    "config_schema": [
        {"name": "max_steps", "type": "integer", "label": "Max Steps", "description": "Maximum recipe steps kept (1-12).", "required": False, "default": 8},
        {"name": "max_chars", "type": "integer", "label": "Max Field Chars", "description": "Per param/value/hint char cap (1-500).", "required": False, "default": 300},
    ],
}
```

## Handler plan (`handler.py`)
- Class `RecipeCaptureHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`. No cross-app imports, no core edits, no I/O, no network,
  no new shared helper.
- **State:** the last capture is echoed into this app's own tab via
  `_update_tabs` (tab-authoritative — no new `#115` global); `op=clear` resets.
  Harness keys (`agent_id`, `_app_config`) are trusted/injected (#107); caps
  via `ctx.get_app_config` with an in-action fallback.
- **Input:** `run_json` decoded from a JSON string or object; accept a
  `run_log` report (`steps` list of `{step, app_id, status, summary, tab_ref}`)
  and optional `goal`/`status`. Optional `handoff_json` (`{name: value}`) and
  `contract_json` (`{app_id: {accepts, produces}}`) are char-capped. Malformed
  JSON or a non-object report → clean `success=False` error, state unchanged.
- **Build (the core):** for each run step (filtered by `only_ok`, capped by
  `max_steps`) emit a `recipe_book` step `{app_id, tab_label, params}`:
  - `app_id` from the step; `tab_label` from `tab_ref`/`step` (capped).
  - Recover `params` deterministically: (a) parse `summary` for literal
    `key=value` fragments (value capped); (b) fill from `handoff_json` values
    whose name matches an `accepts` key for that `app_id` in
    `contract_json`, when provided.
  - **Tokenization:** if a recovered value equals (or is a capped substring
    of) a `handoff_card` value that was produced by an earlier step's
    `summary`/`tab_ref`, replace it with `{{<earlier_label>.<field>}}` and add a
    `{token, from_step, field}` row — this is the shape `workflow` and
    `plan_validate` already understand. `param_mode=literal` skips tokenizing;
    `both` keeps the literal under a parallel key.
  - **Gaps:** a step with no recoverable param and no handoff/contract match
    gets a `{step, app_id, reason, hint}` gap row (hint = a ready-to-paste
    `handoff_card`/`contract_ledger` capture prompt), not a silent empty param.
  - `success=True` even with gaps (gaps are data, not errors). No usable steps
    at all → clean error.
- **Ready-to-paste hand-offs:** `recipe_json` = `json.dumps(steps)` capped via
  `output.truncate_text`; `recipe_params` = `{"op":"save","name":<name>,
  "title":<title>,"steps":<steps>}` for `recipe_book`; `validate_params` =
  `plan_validate` params carrying the same `steps` so the captured recipe is
  checked before it is saved/run.
- **generate_interface:** `interface.build_interface` — header
  `[recipe_capture] (label)`, `Recipe: <name> — <title>`, `Steps: n  Tokens: m
  Gaps: g`, a capped list of `<app_id> (label) <- {{token}}` rows, capped gap
  lines, and the `recipe_params`/`validate_params` hints; cap ~50 lines via
  `output.truncate_lines`. Empty hint:
  `execute with {"op":"capture","run_json":<run_log report>,"name":"..."}`.
- **get_action_summary:** `recipe_capture: <op> -> <name> steps=<n> tokens=<m> gaps=<g>`.
- **Safety:** deterministic, tab-state only, read-only on other tabs, no
  filesystem/DB/network/shell writes, no secrets, bounded
  steps/tokens/gaps/chars. Never executes a workflow or saves a recipe itself
  — the agent/human pastes the hand-off after review. No new shared helper.

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → install/enable `recipe_capture`, `run_log`,
   `handoff_card`, `recipe_book`, `plan_validate`.
2. `{"open_app": "recipe_capture", "params": {}}` → READ header and the
   "capture" hint.
3. First run a tiny composed flow so a real trace exists: `run_log` `start`,
   `record` 3 ok steps (`web_search`, `fetch_url`, `answer_draft`) with
   `tab_ref` labels `search`, `page`, `ans` and `summary` strings carrying
   `url=https://example.com`; `handoff_card` capture `url=https://example.com`
   at the `search` step.
4. `{"command": "execute", "app_id": "recipe_capture", "action": {"op": "capture", "run_json": <run_log report>, "handoff_json": {"url": "https://example.com"}, "contract_json": {"fetch_url": {"accepts":["url"],"produces":["text"]}}, "name": "research3", "title": "Three-step research"}}`
   → READ `Steps: 3`, a `{{search.url}}` token on the `fetch_url` step, a
   `recipe_json` and ready-to-paste `recipe_params`/`validate_params`.
5. Paste `recipe_params` into `recipe_book` (`save`) → READ the saved
   `research3` recipe; paste `validate_params` into `plan_validate` → READ the
   validation verdict for the captured steps.
6. Gap path: capture a run whose `fetch_url` step has no summary params and no
   handoff match → READ a `gaps` row for that step with a capture hint, and
   `success=True`.
7. `param_mode=literal` → READ the literal value and no token row;
   `only_ok=false` on a run with a failed step → READ that step included.
8. Error paths: malformed `run_json`, empty `name`, and a report with no usable
   steps → each READ a clean `success=False` error.
9. `{"op": "clear"}` → READ empty; `{"list_tabs": true}` → confirm a single
   capture tab; `{"close_tab": "<id>"}` → close it.

## Owning dept: **media**
Rationale: it is compose/assembly work beside `recipe_book`, `workflow`,
`stage_digest` and `handoff_card`, consumes the shapes those apps already
emit, and is tab-state only with no I/O or new shared helper. Queue rank:
**first in the media queue** — media is deep with pending apps, but this one is
cheap and closes the loop by converting a `goal_gate`-approved run into a
validated, reusable recipe, removing the per-turn recipe re-authoring that
VISION.md lens #3 calls out. It does not overlap `run_log` (trace only),
`recipe_book` (storage only) or `contract_ledger` (shapes only).
