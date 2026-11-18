# Proposal: `step_memo` (media)

Status: accepted by gate (2026-11-18) — built by dept/media (commit 692f932, "dept/media: add step_memo app") and merged to main by gate (2026-11-18, merge 494994f, "gate: merge build/media (step_memo app)"); live in `apps/step_memo/`, checked off in `BATCH-QUEUE.md` and listed in README (128 apps). media-check #7241 per-app CHECK PASS (1/1 apps PASS, canonical simulator clean, branch owned-only; HEAD at 0b06133 == build/media); gate's post-merge `python3 tests/sim_observe.py` (exit 0, all 54 manifests OK, 128-app catalog incl. `step_memo`; full session start / catalog / open→execute→close / write→read roundtrip / terminal echo / garbage feedback all observed, OBSERVE SESSION COMPLETE) is the final proof. See `proposals/README.md`.

## Purpose (the weakness)
The compose stack can plan (`task_board`/`recipe_book`), pre-flight
(`plan_validate`/`plan_readiness`), fan out (`workflow`), bind and route
(`handoff_card`/`param_bridge`/`branch_gate`), repeat (`loop_control`), collect
(`stage_digest`/`branch_merge`), log (`run_log`), checkpoint (`run_checkpoint`)
and adapt (`replan`). What it lacks is **result reuse**: nothing remembers
"app X with these exact params produced these result fields last time".

Agents therefore:

1. **Re-execute identical work.** A `loop_control` pass whose input params did
   not change, a `plan_dryrun` followed by the real run, and a `replan` that
   retries the same step all call the same app with the same params again —
   re-fetching, re-querying and re-computing until the context is flooded
   (VISION.md auditor lens #3, *waste*: "every wasted token ... is paid on
   EVERY turn").
2. **Get drifting results across retries.** Identical inputs are recomputed
   from live tabs that have since changed, so a "retry" quietly returns a
   different value and the agent cannot tell reuse from re-derivation.
3. **Have no hit/miss signal a human can see.** A person stepping into the
   simulator sees the step run again with no indication that its result was
   already available; `run_checkpoint` resumes by *step id* and stores cards,
   never a result keyed by params, and `run_log` records history but never
   hands a value back.

`step_memo` is a per-agent **tab-state memoization ledger**: key a capped
snapshot of result fields by `(app_id, canonicalized params)` (sorted keys,
capped strings), with `put` / `get` / `reuse` / `list` / `clear` ops, hit/miss
counts and last-seen turn. `reuse` emits a ready-to-paste `handoff_card.capture`
params sketch (or a direct value map) for a hit. It is deliberately a *ledger*,
not an executor — it never runs the target app; the agent hands it the result.
Read-only on other tabs, stdlib, deterministic, no I/O.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "step_memo",
    "name": "Step Memo",
    "description": (
        "Per-agent tab-state memoization ledger for composed runs: store a "
        "capped result-field snapshot keyed by (app_id, canonicalized params), "
        "get/reuse hits as ready-to-paste handoff_card values, track hit/miss "
        "counts. Never runs apps; offline, stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🗂️",
    "parameters": [
        {"name": "op", "type": "string", "description": "put|get|reuse|list|clear (default get).", "required": False, "default": "get", "enum": ["put", "get", "reuse", "list", "clear"]},
        {"name": "app_id", "type": "string", "description": "Target app id for put/get/reuse (part of the memo key).", "required": False},
        {"name": "params", "type": "dict", "description": "Params dict to canonicalize into the key (a JSON string is also accepted).", "required": False},
        {"name": "result", "type": "dict", "description": "For put: {field: value} result snapshot to memoize (JSON string also accepted).", "required": False},
        {"name": "fields", "type": "list", "description": "Optional subset of result field names to store (put); default all.", "required": False},
        {"name": "tab_ref", "type": "string", "description": "Optional source tab label recorded with the entry (put).", "required": False, "default": ""},
        {"name": "agent_id", "type": "string", "description": "State owner (trusted harness id injected by the runner).", "required": False, "default": ""},
        {"name": "turn", "type": "integer", "description": "Optional agent turn number for last_turn (injected; data only).", "required": False, "default": 0},
        {"name": "state_seed", "type": "string", "description": "Optional JSON state seed; when given, overrides tab state (human transplant).", "required": False},
        {"name": "max_entries", "type": "integer", "description": "Max memo entries retained (1-100).", "required": False, "default": 40},
        {"name": "max_fields", "type": "integer", "description": "Max result fields per entry (1-40).", "required": False, "default": 16},
        {"name": "max_chars", "type": "integer", "description": "Per key/value char cap (max 2000).", "required": False, "default": 400},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op was applied (a miss is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "key", "type": "string", "description": "Short canonical key (hash prefix) for the app_id+params pair.", "required": False},
        {"name": "hit", "type": "boolean", "description": "True when get/reuse found an entry for the key.", "required": False},
        {"name": "entry", "type": "dict", "description": "Capped {app_id, params, fields, tab_ref, hits, last_turn} for the key (get/reuse/put).", "required": False},
        {"name": "values", "type": "dict", "description": "Capped {field: value} result snapshot on a hit.", "required": False},
        {"name": "reuse_hint", "type": "string", "description": "Ready-to-paste handoff_card.capture params sketch carrying the memoized fields (reuse).", "required": False},
        {"name": "entries", "type": "list", "description": "Capped [{key, app_id, hits, last_turn}] overview (list).", "required": False},
        {"name": "hit_count", "type": "integer", "description": "Total hits recorded across retained entries.", "required": False},
        {"name": "miss_count", "type": "integer", "description": "Total misses observed this session.", "required": False},
        {"name": "report", "type": "string", "description": "Compact tab-readable memo state: entries, hits, misses, top reused keys.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when entries/fields/values/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on invalid op, missing app_id/params/result, bad caps or malformed JSON.", "required": False},
    ],
    "config_schema": [
        {"name": "max_entries", "type": "integer", "label": "Max Entries", "description": "Maximum memo entries retained (1-100).", "required": False, "default": 40},
        {"name": "max_fields", "type": "integer", "label": "Max Fields", "description": "Maximum result fields per entry (1-40).", "required": False, "default": 16},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per key/value char cap (max 2000).", "required": False, "default": 400},
    ],
}
```

## Handler plan (`handler.py`)
- Class `StepMemoHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  No cross-app imports, no core edits, no I/O — the target app is never called.
- **State:** canonical `entries` dict keyed by `agent_id`, mapping `key →
  {app_id, params, fields, tab_ref, hits, last_turn}` (the `run_log`/
  `run_checkpoint` module-dict pattern). An explicit `state_seed` always wins
  so a human can seed/transplant state. Echo the memo state to this app's own
  tab via `_update_tabs` under the same `_tab_label` so it survives the
  per-turn context rebuild. Harness keys are trusted/injected (issue #107);
  read caps via `ctx.get_app_config` with an in-action fallback.
- **Key:** `sha256(json.dumps({"app_id": app_id, "params": canonical(params)},
  sort_keys=True, separators=(",", ":")))` with string values capped at
  `max_chars`; expose a short `key` prefix. Params order therefore never
  creates a false miss. `canonical` recursively sorts dict keys and caps
  strings/lists (stdlib `json`/`hashlib`/`collections`).
- **Ops:** `put` stores/overwrites the capped `fields` subset of `result`,
  resets `hits` only on a genuine value change; `get` returns `hit/values/
  entry` and increments `hits` on a hit (miss increments `miss_count`);
  `reuse` is `get` plus a ready-to-paste `handoff_card.capture` params sketch;
  `list` shows an overview; `clear` wipes state (or one key). Missing
  `app_id`/`params`/`result`, malformed JSON, invalid op or bad caps → clean
  `success=False` errors. Prune to `max_entries` oldest by `last_turn`.
- **generate_interface:** `interface.build_interface` — header
  `[step_memo] (label)`, `Entries: N  Hits: H  Misses: M`, capped
  `↻ <app_id>(<key>) ×<hits> last=<turn>` rows and the top reused keys via
  `output.truncate_lines` (~40 lines). Empty hint: `execute with
  {"op":"put","app_id":"fetch_url","params":{...},"result":{...}}`.
- **get_action_summary:** `step_memo: <op> key=<prefix> hit=<bool> entries=N hits=H misses=M`.
- **Safety:** deterministic, tab-state only, stdlib only; no app execution,
  file/network/shell I/O, no writes outside its tab, no secrets; bounded
  entries/fields/chars. No new shared helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `step_memo`.
2. `{"open_app": "step_memo", "params": {}}` → READ header + "Not executed
   yet" hint.
3. `put` `{"app_id":"fetch_url","params":{"url":"https://example.com/a"},
   "result":{"title":"A","status":200},"tab_ref":"page-a"}` → READ
   `Entries: 1  Hits: 0`.
4. `get` with the same `app_id` but params keys in a different order → READ
   `hit=true`, `values={"title":"A","status":200}`, `hits` incremented —
   canonical key ignored key order.
5. `get` with `{"url":"https://example.com/b"}` → READ `hit=false`,
   `miss_count=1`, no values.
6. `reuse` with the original params → READ a ready-to-paste
   `handoff_card.capture` params sketch carrying `title`/`status`.
7. `{"op":"put","fields":["title"]}` on a new key → READ the entry stores only
   `title`; `{"op":"list"}` → READ the overview rows with hit counts;
   `{"op":"clear"}` → READ an empty memo.
8. `put` with no `app_id`, malformed `result` JSON, or `max_fields=99` → READ
   clean `success=False` errors; `max_entries=1` with two entries → READ
   `truncated=true` and one retained entry.
9. `{"list_tabs": true}` → confirm a single step-memo tab;
   `{"close_tab": "<id>"}` → close loop.

## Owning dept: **media**
Rationale: it is the execution-efficiency layer of the compose stack, beside
`workflow`/`recipe_book`/`loop_control`/`plan_dryrun`/`run_log` — tab-state
only, stdlib, no new shared helper. Queue rank: **next genuinely unbuilt
media app** — the six older unchecked compose entries (`handoff_card`,
`branch_gate`, `loop_control`, `plan_validate`, `data_join`, `recipe_book`) are
already built and builders will skip them as done, so `step_memo` is the first
real new build in `queues/media.md`. It attacks the VISION.md waste lens
directly: repeated loop/dry-run/retry steps stop re-executing and re-injecting
identical results on every turn. Distinct from `run_checkpoint` (resumes by
step id, stores cards/plan — not results keyed by params, no hits), `run_log`
(past trace, never returns a value), `stage_digest` (snapshot of open tabs),
`handoff_card` (named values, no param key or hit/miss accounting),
`param_bridge` (shape bridging) and `context_audit` (detects context bloat but
does not memoize). Proposed by ideate 2026-11-18.
