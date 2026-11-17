# Proposal: `run_budget` (media)

Status: accepted by gate (2026-11-17) — queued in `queues/media.md` and `BATCH-QUEUE.md`; not built yet. See `proposals/README.md`.

## Purpose (the weakness)
The compose stack can plan, validate, fan out, collect, merge, bind, route,
repeat and log: `task_board`/`recipe_book` plan, `plan_validate` pre-flights,
`workflow` fans out, `stage_digest` collects, `data_join` merges,
`handoff_card` binds, `branch_gate` routes, `loop_control` repeats and
`run_log` records the trace. What it lacks is a **runtime resource governor** —
a single place that says "how much of this run have we spent, and are we still
within limits?". Existing bounds are local: `loop_control.max_iterations` caps
one loop, `plan_validate`'s step cap checks a plan *before* it runs, and
`run_log` records history but never judges it. Concretely, agents:

1. **Spin until the context is flooded.** Nothing counts steps, tool calls,
   fetches or injected characters across a whole composed run, so a recipe that
   loops or re-fetches can run until `past_actions`/tabs are stuffed and the
   per-turn prompt bloats (VISION.md auditor lens #3, waste).
2. **Have no global stop signal.** `loop_control` can stop *its own* loop, but
   a sequence of loops/steps has no shared "budget exhausted → halt" flag, so
   agents keep composing long after the useful work is done.
3. **Cannot answer "are we still within budget?"** mid-run. A human stepping
   into the simulator sees the tabs but no compact used/limit/remaining ledger
   for the run.

`run_budget` is a per-agent, tab-state **budget ledger** for composed runs:
`define` a named budget (`max_steps`, `max_tool_calls`, `max_fetches`,
`max_context_chars`, `max_agent_seconds`), `charge` usage per step (idempotent by
step id so loop retries don't double-count), `observe`/`report` remaining budget
and a `within_budget`/`halt` signal, and `list`/`clear` runs. It is deliberately
distinct from `loop_control` (per-loop iteration cap), `plan_validate` (static
pre-flight) and `run_log` (past history): this is *runtime cross-step
governance*. Tab-state only, stdlib, no I/O, fully human-observable in the
simulator.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "run_budget",
    "name": "Run Budget",
    "description": (
        "Per-agent tab-state resource governor for composed runs: define named "
        "budgets (steps/tool_calls/fetches/context_chars/agent_seconds), charge "
        "usage idempotently by step id, and report used/limit/remaining with a "
        "within_budget flag and a halt reason when a limit is hit. No I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "⏱️",
    "parameters": [
        {"name": "op", "type": "string", "description": "define|charge|observe|report|list|clear (default report).", "required": False, "default": "report", "enum": ["define", "charge", "observe", "report", "list", "clear"]},
        {"name": "run_id", "type": "string", "description": "Named run budget (default 'default').", "required": False, "default": "default"},
        {"name": "goal", "type": "string", "description": "Optional run goal text stored with the budget (op=define).", "required": False},
        {"name": "max_steps", "type": "integer", "description": "Max steps for op=define (1-1000).", "required": False, "default": 100},
        {"name": "max_tool_calls", "type": "integer", "description": "Max tool calls for op=define (1-1000).", "required": False, "default": 200},
        {"name": "max_fetches", "type": "integer", "description": "Max network fetches for op=define (0-1000).", "required": False, "default": 50},
        {"name": "max_context_chars", "type": "integer", "description": "Max injected context chars for op=define (1-1000000).", "required": False, "default": 100000},
        {"name": "max_agent_seconds", "type": "integer", "description": "Max simulated agent-seconds for op=define (0-100000).", "required": False, "default": 3600},
        {"name": "step", "type": "string", "description": "Step id/label for op=charge; re-charging the same id updates (idempotent).", "required": False},
        {"name": "kind", "type": "string", "description": "Resource charged: step|tool_call|fetch|char|second (op=charge).", "required": False, "default": "step", "enum": ["step", "tool_call", "fetch", "char", "second"]},
        {"name": "amount", "type": "number", "description": "Amount to charge (op=charge, default 1).", "required": False, "default": 1},
        {"name": "max_runs", "type": "integer", "description": "Max named budgets retained (1-30).", "required": False, "default": 10},
        {"name": "max_steps_ledger", "type": "integer", "description": "Max charge ledger rows per run (1-200).", "required": False, "default": 60},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op was applied (halt is a valid result, not an error).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "run_id", "type": "string", "description": "Named run budget affected.", "required": False},
        {"name": "within_budget", "type": "boolean", "description": "True while every used value is within its limit.", "required": False},
        {"name": "halted", "type": "boolean", "description": "True when at least one limit has been reached/exceeded.", "required": False},
        {"name": "halt_reason", "type": "string", "description": "Comma-separated resource kinds that hit a limit.", "required": False},
        {"name": "used", "type": "object", "description": "Current {step, tool_call, fetch, char, second} usage.", "required": False},
        {"name": "limits", "type": "object", "description": "Configured limits per resource kind.", "required": False},
        {"name": "remaining", "type": "object", "description": "limits - used per kind (floored at 0), capped for display.", "required": False},
        {"name": "ledger", "type": "list", "description": "Capped [{step, kind, amount}] charge rows.", "required": False},
        {"name": "report", "type": "string", "description": "Compact used/limit/remaining + halt text (report/observe).", "required": False},
        {"name": "runs", "type": "list", "description": "Capped [{run_id, within_budget, halted}] overview (list).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when runs/ledger/text were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on invalid op/kind/amount, unknown run_id or duplicate define.", "required": False},
    ],
    "config_schema": [
        {"name": "max_runs", "type": "integer", "label": "Max Runs", "description": "Maximum named budgets retained (1-30).", "required": False, "default": 10},
        {"name": "max_steps_ledger", "type": "integer", "label": "Max Ledger Rows", "description": "Maximum charge rows per run (1-200).", "required": False, "default": 60},
    ],
}
```

## Handler plan (`handler.py`)
- Class `RunBudgetHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  No cross-app imports, no core edits, no I/O.
- **State:** a `budgets` dict keyed by `agent_id` then `run_id`, each holding
  `{goal, limits, used{}, ledger[]}`, tab-authoritative via an explicit
  `budgets_state` param plus `_update_tabs` echo under the same `_tab_label`
  — the pattern used by handoff_card/branch_gate/run_log (no module-global
  ledger, so no new #115 instance). An explicit `budgets_state` always wins so
  a human can seed/transplant state. Harness keys trusted/injected (#107);
  caps via `ctx.get_app_config` with in-action fallback.
- **Ops:** `define` creates a budget from the `max_*` params (reject duplicate
  id, cap runs at `max_runs`, clamp all limits); `charge` adds `amount` to
  `used[kind]` and appends a capped `{step, kind, amount}` ledger row — when
  `step` is supplied, re-charging that id *replaces* the prior row's amount
  (delta-adjusting `used`) so `loop_control` retries stay idempotent; `observe`
  reports without mutating; `report` computes `remaining = max - used`
  (floored at 0), `within_budget = all used <= limit`, `halted = any used >=
  limit` with `halt_reason` listing the kinds that hit a limit; `list` emits a
  capped overview; `clear` removes a run. Invalid `op`/`kind`, non-positive
  `amount`, unknown `run_id` and duplicate `define` → clean `success=False`
  errors. A halt is a valid result (`success=True`), not an error.
- **generate_interface:** `interface.build_interface` — header
  `[run_budget] (label)`, `Run: <id>  Goal: <goal>  Within: yes/no  Halt: <reason>`,
  capped `Steps/ToolCalls/Fetches/ContextChars/AgentSec: used/limit (remaining)`
  lines and a capped recent-charge ledger via `output.truncate_lines` (~50
  lines). Empty hint: `execute with {"op": "define", "run_id": "r1"}` then
  `{"op": "charge", "run_id": "r1", "step": "s1", "kind": "fetch"}`.
- **get_action_summary:** `run_budget: <op> <run_id> -> within=<bool> halt=<reason>`.
- **Safety:** deterministic, tab-state only, stdlib only; no file/shell/network
  I/O, no writes, no secrets, no execution; bounded runs/ledger/chars. No new
  shared helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `run_budget`.
2. `{"open_app": "run_budget", "params": {}}` → READ header + "Not executed
   yet" hint.
3. `{"command": "execute", "app_id": "run_budget", "action": {"op": "define", "run_id": "r1", "goal": "fix bug", "max_steps": 5, "max_fetches": 2, "max_tool_calls": 10}}`
   → READ `Run: r1`, `Within: yes`, `Halt: -`, zeroed used/limit lines.
4. `{"op": "charge", "run_id": "r1", "step": "s1", "kind": "step"}` and
   `{"op": "charge", "run_id": "r1", "step": "f1", "kind": "fetch"}` →
   READ `Steps: 1/5`, `Fetches: 1/2`, a 2-row ledger, `Within: yes`.
5. `{"op": "report", "run_id": "r1"}` → READ compact used/limit/remaining
   text; `{"op": "observe", "run_id": "r1"}` → READ report with unchanged
   usage (no mutation).
6. Charge `f2` (fetch 2/2) then `f3` (fetch 3/2) → READ `Halted: true`,
   `Halt: fetch`, `Within: no`, `Fetches: 3/2`.
7. Re-charge `step: "s1"` with `kind: "step"`, `amount: 3` → READ `Steps: 3/5`
   (replaced, not 4) — idempotent retry accounting.
8. `{"op": "charge", "run_id": "r1", "step": "x", "amount": -1}`,
   `{"op": "charge", "run_id": "nope"}`, duplicate `define`, `{"kind": "bogus"}`
   → READ clean `success=False` errors.
9. `{"op": "list"}` → READ overview row for `r1`; `max_steps_ledger=1` →
   READ `truncated=True`; `{"op": "clear", "run_id": "r1"}` → list READ empty.
10. `{"list_tabs": true}` → confirm `_update_tabs` kept a single budget tab;
    `{"close_tab": "<id>"}` → close loop.

## Owning dept: **media**
Rationale: it is the runtime governor of the compose stack, beside `run_log`
(history) and `plan_validate` (pre-flight) — tab-state, stdlib, no new shared
helper. Queue rank: **second in the media queue**, behind the pending
`run_log`: `run_log` records what a composed run did, this decides when the run
has spent its budget and should halt, so the two form the runtime
observability/governance pair. Distinct from `loop_control` (a single loop's
iteration cap) — this bounds the whole run across loops, steps and fetches.
