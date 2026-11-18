# Proposal: `failure_recovery` (media)

Status: accepted by gate (2026-11-17) — built by dept/media (commit 61b1c68) and merged to main by gate (2026-11-18, merge 38225b1); live in `apps/failure_recovery/`, checked off in `BATCH-QUEUE.md` and listed in README. Gate's post-merge `tests/sim_observe.py` (exit 0, all 41 checked manifests OK, 95-catalog app incl. failure_recovery) plus an independent manifest/handler contract check (dir==app_id, AppHandler present, py_compile OK) is the final proof. See `proposals/README.md`.

## Purpose (the weakness)
The compose stack can plan, validate, fan out, bind, route, repeat, log and
budget: `task_board`/`recipe_book` plan, `plan_validate` pre-flights, `workflow`
fans out, `handoff_card` binds, `branch_gate` routes on field values,
`loop_control` repeats on data conditions, `run_log` records failures, and
`run_budget` counts spend. What it lacks is **failure semantics** — a place that
says what to do *after* a step fails. Agents therefore:

1. **Retry forever or give up too early.** A stale `patch_apply` hunk or a
   `fetch_url` timeout is often recoverable on a second attempt, but with no
   policy the agent either re-runs the same call with the same params until
   `run_budget` halts it, or abandons a step that would have succeeded.
2. **Improvise the fallback each turn.** When a primary app fails there is no
   recorded "try X instead" (e.g. fall back from `fetch_url` to
   `source_rank`'s cached note), so the substitute is reconstructed ad hoc and
   inconsistently, and the recovery path is lost to the next context rebuild.
3. **Cannot see recovery state in the simulator.** A human stepping in sees the
   failed tab but no compact attempt/backoff/next-action view — exactly the
   place composed pipelines go wrong (VISION.md auditor lens #2/#3).

`failure_recovery` is a per-agent, tab-state **recovery-policy engine**:
`define` a named policy (per `app_id` and optional error class: `max_attempts`,
`backoff_seconds`, `fallback` app+params, `on_exhaust` = abort|skip), `decide`
over a failed step (current attempt + error class, optionally merged from a
`run_log` failure row) emitting one of `retry`/`fallback`/`skip`/`abort` with a
ready-to-paste `next_params` sketch and a `_wait_seconds` backoff hint, and
`list`/`clear` policies. It is deliberately distinct from `branch_gate` (routes
on field values, no attempt/error state) and `loop_control` (repeats on data
conditions, no failure handling). Tab-state only, stdlib, no I/O, fully
human-observable in the simulator.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "failure_recovery",
    "name": "Failure Recovery",
    "description": (
        "Per-agent tab-state recovery-policy engine for composed runs: define "
        "per-app failure policies (max attempts, backoff, fallback app+params, "
        "exhaust action), decide retry/fallback/skip/abort for a failed step with "
        "ready-to-paste next params and a wait hint, list/clear policies. No I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🩹",
    "parameters": [
        {"name": "op", "type": "string", "description": "define|decide|list|clear (default decide).", "required": False, "default": "decide", "enum": ["define", "decide", "list", "clear"]},
        {"name": "policy_id", "type": "string", "description": "Named policy (default uses app_id).", "required": False, "default": ""},
        {"name": "app_id", "type": "string", "description": "App the failed step belongs to (define/decide).", "required": False},
        {"name": "error_kind", "type": "string", "description": "Failure class to match, or '*' for any (default '*').", "required": False, "default": "*"},
        {"name": "max_attempts", "type": "integer", "description": "Total attempts before on_exhaust (1-10, default 3).", "required": False, "default": 3},
        {"name": "backoff_seconds", "type": "integer", "description": "Simulated seconds to wait before retry (0-3600, default 1).", "required": False, "default": 1},
        {"name": "fallback_app", "type": "string", "description": "App id to try on exhaustion when on_exhaust=fallback.", "required": False},
        {"name": "fallback_params_json", "type": "string", "description": "JSON object of ready-to-paste fallback app params.", "required": False, "default": "{}"},
        {"name": "on_exhaust", "type": "string", "description": "abort|fallback|skip when attempts run out (default abort).", "required": False, "default": "abort", "enum": ["abort", "fallback", "skip"]},
        {"name": "step", "type": "string", "description": "Step id for idempotent attempt counting (default uses app_id).", "required": False},
        {"name": "attempt", "type": "integer", "description": "Explicit current attempt number (1-based); overrides tracked count.", "required": False, "default": 0},
        {"name": "run_id", "type": "string", "description": "Optional run_id to look up a run_log failure row for attempt/error_kind.", "required": False},
        {"name": "max_policies", "type": "integer", "description": "Max named policies retained (1-30).", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "description": "Per param/reason char cap (max 2000).", "required": False, "default": 400},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op applied (a decision to abort is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "action", "type": "string", "description": "retry|fallback|skip|abort.", "required": False},
        {"name": "next_params", "type": "string", "description": "Ready-to-paste JSON params sketch for the decided action.", "required": False},
        {"name": "wait_seconds", "type": "integer", "description": "Backoff to hand to _wait_seconds before a retry/fallback.", "required": False},
        {"name": "attempt", "type": "integer", "description": "Attempt number this decision is for.", "required": False},
        {"name": "max_attempts", "type": "integer", "description": "Configured attempt cap for the matched policy.", "required": False},
        {"name": "reason", "type": "string", "description": "Why this action was chosen (match, attempt, exhaustion, no-policy default).", "required": False},
        {"name": "matched_policy", "type": "string", "description": "Policy id matched, or '' for the built-in default (skip).", "required": False},
        {"name": "policies", "type": "list", "description": "Capped [{policy_id, app_id, error_kind, action}] overview (list).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when policies/params/text were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on invalid op/on_exhaust, missing app_id or bad fallback JSON.", "required": False},
    ],
    "config_schema": [
        {"name": "max_policies", "type": "integer", "label": "Max Policies", "description": "Maximum named policies retained (1-30).", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per param/reason char cap (max 2000).", "required": False, "default": 400},
    ],
}
```

## Handler plan (`handler.py`)
- Class `FailureRecoveryHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`;
  optional read-only `tabs` for a `run_log` failure lookup). No cross-app
  imports, no core edits, no I/O.
- **State:** canonical `policies` dict and `attempts` counter keyed by
  `agent_id` then `step`/`app_id`, echoed into this app's own tab via
  `_update_tabs` under the same `_tab_label` so it survives the per-turn context
  rebuild (the `task_board`/`run_log` tab-authoritative pattern — no new #115
  global). An explicit `policies_state`/`attempts_state` param always wins so a
  human can seed/transplant state. Harness keys trusted/injected (#107); caps via
  `ctx.get_app_config` with an in-action fallback.
- **Ops:**
  - `define` — create/replace a policy keyed by `(app_id, error_kind)` under
    `policy_id`; clamp `max_attempts` 1-10, `backoff_seconds` 0-3600; validate
    `on_exhaust`; parse `fallback_params_json` (must be a JSON object) and cap
    policies at `max_policies`.
  - `decide` — resolve `attempt` explicitly or from the tracked counter
    (idempotent by `step`: re-deciding the same step with the same attempt does
    not double-count); when `run_id` is supplied, optionally merge
    `error_kind`/attempt from a `run_log` failure row via allowlisted field
    reads. Match a policy by exact `error_kind` else `'*'`; if none, return the
    built-in default `action='skip'` with `matched_policy=''`. If
    `attempt < max_attempts` → `retry` with the original step params and a
    `wait_seconds=backoff_seconds` hint. On exhaustion: `abort` (no next
    params), `skip` (continue with empty params), or `fallback` (next params =
    parsed `fallback_params_json`, `wait_seconds=backoff_seconds`). A decision
    to abort/skip is `success=True` (a valid outcome, not an error).
  - `list` — capped policy overview; `clear` — remove a policy (or all with
    `policy_id=''`). Invalid `op`/`on_exhaust`, missing `app_id` on
    define/decide, bad fallback JSON → clean `success=False` errors.
- **generate_interface:** `interface.build_interface` — header
  `[failure_recovery] (label)`, `Policies: P  Last: <app_id> -> <action> (attempt n/m)`,
  capped `Policy <id>: <app_id>/<error_kind> -> <on_exhaust> backoff=<s>` rows and
  a `Next: {json}  Wait: <s>s` / `Reason:` block via `output.truncate_lines`
  (~50 lines). Empty hint: `execute with {"op": "define", "app_id": "patch_apply", "max_attempts": 2, "on_exhaust": "fallback", "fallback_app": "read_from_file"}`.
- **get_action_summary:** `failure_recovery: <app_id> -> <action> attempt=<n>/<m>`.
- **Safety:** deterministic, tab-state only, stdlib only; no file/shell/network
  I/O, no writes, no secrets, no execution, no tab mutation outside this app
  (allowlisted read of a `run_log` failure row only); bounded policies/params.
  No new shared helper (reuses `interface`/`output`, optional already-requested
  `tabs` helper with offline fallback).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `failure_recovery`.
2. `{"open_app": "failure_recovery", "params": {}}` → READ header + "Not executed
   yet" hint.
3. `execute {"op": "define", "policy_id": "p1", "app_id": "patch_apply",
   "error_kind": "stale_hunk", "max_attempts": 2, "backoff_seconds": 1,
   "on_exhaust": "fallback", "fallback_app": "read_from_file",
   "fallback_params_json": "{\"path\": \"a.txt\"}"}` → READ the policy row.
4. `decide {"app_id": "patch_apply", "error_kind": "stale_hunk", "step": "s1",
   "attempt": 1}` → READ `action=retry`, `wait_seconds=1`, `attempt=1/2` and a
   ready-to-paste `next_params`.
5. `decide` the same step with `attempt: 2` → READ `action=fallback`,
   `next_params` carrying `read_from_file`/`path=a.txt`, `wait_seconds=1`.
6. Re-decide step `s1` at attempt 2 → READ unchanged (idempotent attempt
   counting); change `on_exhaust` policy to `abort` → READ `action=abort` with
   no next params and `success=True`.
7. `decide {"app_id": "unknown_app", "error_kind": "x"}` → READ built-in default
   `action=skip`, `matched_policy=''`.
8. `{"op": "define", "app_id": "x", "on_exhaust": "maybe"}` and
   `fallback_params_json="[1,2]"` → READ clean `success=False` errors;
   `{"op": "list"}` → READ overview; `{"op": "clear", "policy_id": "p1"}` →
   list READ empty.
9. `{"list_tabs": true}` → confirm `_update_tabs` kept a single recovery tab;
   `{"close_tab": "<id>"}` → close loop.

## Owning dept: **media**
Rationale: it is the failure-handling primitive of the compose control surface,
beside `branch_gate` (route), `loop_control` (repeat) and `run_budget` (govern)
— tab-state, stdlib, no I/O, no new shared helper. Queue rank: **third in the
media queue**, behind the pending `run_log` (first) and `run_budget` (second):
this consumes `run_log`'s failure records and `run_budget`'s remaining budget to
decide a recovery action, so both must precede it. It turns "a step failed" from
an improvised, budget-burning decision into a recorded retry/backoff/fallback
policy a human can inspect in the simulator.
