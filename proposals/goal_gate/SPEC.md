# Proposal: `goal_gate` (media)

Status: accepted by gate (2026-11-18) — built by dept/media (commit 3d582e5) and merged to main by gate (2026-11-18, merge e3457f2); live in `apps/goal_gate/`, checked off in `BATCH-QUEUE.md` and listed in README (102 apps). media-check #6891 PASS verified manifest/handler + open→execute→READ context with no simulator drift; gate's post-merge `tests/sim_observe.py` ran clean (exit 0, all manifests OK, 102-app catalog incl. goal_gate) as final proof. See `proposals/README.md`.

## Purpose (the weakness)
"Composing existing apps" is where agents are weakest, and the compose stack now
checks every *step* — but nothing checks the *outcome*.

1. **All steps green ≠ goal met.** `step_check` judges each step's result shape,
   `plan_dryrun` rehearses the data flow, `run_log` records the trace and
   `stage_digest` collects stage status — yet an agent can execute the whole
   recipe, mark every stage done and still hand back a partial result that does
   not satisfy what the user actually asked. The failure is one level above the
   "step 4 partial staged tabs" problem the whole stack exists to prevent.
2. **There is no acceptance-criteria ledger.** `task_board` tracks checklist
   *completion* (a box is ticked when a step runs), not whether the criterion
   behind the box was met. Nothing holds "goal + explicit success criteria +
   observed results" together and scores them.
3. **Existing gates are too narrow to catch it.** `answer_review` gates only a
   cited answer draft (citations, refuted claims, goal *coverage* of a draft);
   `branch_gate` routes one context; `evidence_matrix`/`query_planner` track
   research coverage. None of them answers, generically, "did this whole run
   meet its acceptance criteria, and if not, what is the next action?"
4. **The agent improvises the final judgement.** With no scoreboard it re-reads
   every tab each turn and guesses whether it is done — re-deriving the verdict
   and often declaring success early (VISION.md lens #3 — wasted tokens paid on
   every turn).

`goal_gate` is a per-agent, tab-state **final outcome verifier** for composed
runs: `set` a goal with explicit acceptance criteria using the same condition
vocabulary as `branch_gate` (`eq|ne|contains|gt|lt|exists`) plus `non_empty` and
`count_at_least`; `capture` named observation snapshots (explicit JSON from
`step_check`/`run_log`/`handoff_card` results, no live-tab I/O); `eval` resolves
each criterion's `source.field` and classifies it `met|unmet|unknown` with a
reason, emitting `met_count`/`unmet_count`/`unknown_count`, a `done` flag, a
`score`, a compact human-readable `report`, the `unmet` ids and a ready-to-paste
`next_hint` selected by `on_unmet` (`replan|resume|refine_question|report`).
`list`/`get`/`clear` inspect. It judges outcomes; it never runs a step or
mutates another tab. Stdlib `json`/`re`, tab-authoritative state, no I/O, fully
human-observable in the simulator.

Distinct from `step_check` (one step's result keys/types, not a final scoreboard),
`answer_review` (answer-draft-only integrity), `stage_digest` (collects stage
status, no criteria), `task_board` (checklist completion, not verification),
`branch_gate` (routing conditions, not a scoreboard), and `run_log` (event log,
not acceptance).

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "goal_gate",
    "name": "Goal Gate",
    "description": (
        "Per-agent tab-state final outcome verifier for composed runs: set a goal "
        "with explicit acceptance criteria (eq/ne/contains/gt/lt/exists/non_empty/"
        "count_at_least), capture named observation snapshots, eval each criterion "
        "to met/unmet/unknown with reasons, and emit counts, a done flag, a score, "
        "a compact report, unmet ids and a ready-to-paste next action. No I/O, no "
        "step execution, no mutation of other tabs."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🎯",
    "parameters": [
        {"name": "op", "type": "string", "description": "set|capture|eval|list|get|clear (default eval).", "required": False, "default": "eval", "enum": ["set", "capture", "eval", "list", "get", "clear"]},
        {"name": "goal", "type": "object", "description": "For set: {id?, text, criteria:[{id, label?, check:{source, field?, op, value?}}]}. A JSON string is also accepted.", "required": False},
        {"name": "observations", "type": "object", "description": "For capture or inline eval: {<source>: <result_json>} named result snapshots (step_check/run_log/handoff_card shape). A JSON string is also accepted.", "required": False},
        {"name": "context", "type": "object", "description": "Optional flat {field: value} map used when a criterion names a bare field instead of a source.field. A JSON string is also accepted.", "required": False},
        {"name": "on_unmet", "type": "string", "description": "Which ready-to-paste next action to emit when eval is not done: replan|resume|refine_question|report (default replan).", "required": False, "default": "replan", "enum": ["replan", "resume", "refine_question", "report"]},
        {"name": "name", "type": "string", "description": "Goal id for get/clear (empty = current goal).", "required": False, "default": ""},
        {"name": "max_criteria", "type": "integer", "description": "Max criteria consumed (1-40).", "required": False, "default": 20},
        {"name": "max_rows", "type": "integer", "description": "Max report/rows entries (1-50).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per value/hint/report char cap (1-1000).", "required": False, "default": 300},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the operation ran (an unmet/partial eval is a valid finding).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "has_goal", "type": "boolean", "description": "True when a goal with criteria is loaded.", "required": False},
        {"name": "goal_id", "type": "string", "description": "Current goal id, or empty.", "required": False},
        {"name": "goal_text", "type": "string", "description": "Capped goal statement.", "required": False},
        {"name": "criteria_count", "type": "integer", "description": "Criteria evaluated.", "required": False},
        {"name": "met_count", "type": "integer", "description": "Criteria classified met.", "required": False},
        {"name": "unmet_count", "type": "integer", "description": "Criteria classified unmet.", "required": False},
        {"name": "unknown_count", "type": "integer", "description": "Criteria with no bound observation.", "required": False},
        {"name": "done", "type": "boolean", "description": "True only when criteria_count>0 and every criterion is met.", "required": True},
        {"name": "score", "type": "string", "description": "Capped '<met>/<count>' scoreboard string.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{id, label, status, observed, expected, reason}] rows, one per criterion.", "required": False},
        {"name": "report", "type": "string", "description": "Capped human-readable goal + per-criterion scoreboard.", "required": False},
        {"name": "unmet", "type": "list", "description": "Capped ids of unmet/unknown criteria.", "required": False},
        {"name": "next_hint", "type": "string", "description": "Ready-to-paste action chosen by on_unmet when not done, else a short 'goal met' confirmation.", "required": False},
        {"name": "goals", "type": "list", "description": "For list: capped [{id, text, criteria_count}] rows.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when criteria/rows/values/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on malformed goal/observations, empty criteria, unknown op/condition/op value.", "required": False},
    ],
    "config_schema": [
        {"name": "max_criteria", "type": "integer", "label": "Max Criteria", "description": "Max criteria consumed (1-40).", "required": False, "default": 20},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Max report/row entries (1-50).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per value/hint char cap (1-1000).", "required": False, "default": 300},
    ],
}
```

## Handler plan (`handler.py`)
- Class `GoalGateHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  No cross-app imports, no core edits, no I/O, no network, no writes, no
  execution, no live-tab reads.
- **Input:** decode `goal` / `observations` / `context` from JSON strings or
  native objects; cap each. `op=set` requires a non-empty `text` and a non-empty
  `criteria` list; each criterion needs a non-empty `id` and a `check` object
  with `source` (or a bare `field`) and an `op` in the allowed set
  `{eq, ne, contains, gt, lt, exists, non_empty, count_at_least}`; an unknown
  condition or invalid `on_unmet` is a clean `success=False` error. `op=clear`
  removes the named goal (or the current one); `list`/`get` inspect.
- **State:** strictly tab-authoritative — goals + observations are passed as
  capped `goal_state` / `observations_state` params and echoed into this app's
  own tab via `_update_tabs` under the same `_tab_label` (the
  `contract_ledger`/`step_check`/`run_checkpoint` pattern). No module-global
  ledger, so no new #115 instance; harness keys trusted (#107); caps via
  `ctx.get_app_config` with in-action fallback.
- **Binding:** for each criterion, resolve `check.source` as a key in
  `observations` (a named result snapshot) then `check.field` as a dotted path
  within it (`a.b.0.c` style, length-capped); a bare `field` with no `source`
  resolves against `context`. A missing source/field yields `status=unknown`
  with a "no observation for <source.field>" reason (not an error).
- **Conditions:** `eq`/`ne` compare normalized scalars (numbers coerced with a
  NaN/inf guard, strings case-sensitive after strip, booleans exact);
  `contains` is case-insensitive substring for strings or membership for lists;
  `gt`/`lt` require numeric operands; `exists` is key presence (truthy value not
  required); `non_empty` checks non-`None`, non-`""`, non-empty list/dict;
  `count_at_least` checks `len(list|str|dict) >= value` (value a non-negative
  int). Each row records `{id, label, status, observed (capped), expected,
  reason}`.
- **Scoring:** `done = (criteria_count>0 and unmet==0 and unknown==0)`;
  `score = "<met>/<count>"`; `report` is a compact header
  (`Goal "<text>": <score> — DONE|INCOMPLETE`) followed by capped one-line rows
  (`✓|✗|? <id> <label> — <reason>`); `unmet` lists unmet+unknown ids.
  `next_hint` is chosen by `on_unmet` when not done: `replan` → ready-to-paste
  `plan_dryrun`/`step_orderer` params; `resume` → `run_checkpoint.resume`;
  `refine_question` → `query_planner.add_query`; `report` → a short
  `notify.send`/`answer_draft` handoff; when done → a "goal met, stop" note.
  All strings/lists capped; `truncated` set when any cap bites. A partial eval
  is still `success=true`.
- **generate_interface:** `interface.build_interface` — header
  `[goal_gate] (label)`, `Goal: <text>  Score: <score>  Done: <bool>`, capped
  `✓|✗|? <id> — <reason>` rows, and a capped `Next: <next_hint>` line via
  `output.truncate_lines` (~50 lines). Empty hint:
  `{"op":"set","goal":{"text":"...","criteria":[{"id":"c1","check":{"source":"s1","field":"ok","op":"eq","value":true}}]}}`.
- **get_action_summary:** `goal_gate: done=<bool> score=<score> unmet=U goal=<id>`.
- **Safety:** deterministic, read-only, stdlib only; no files/shell/network
  I/O, no writes, no execution, no secrets; bounded criteria/rows/values/chars;
  never mutates another tab. No new shared helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `goal_gate`.
2. `{"open_app":"goal_gate","params":{}}` → READ header + "Not executed yet" hint.
3. `set` a goal "Find and cite two sources" with criteria c1 `s1.count >= 2`
   (`count_at_least`), c2 `answer.citations non_empty` → READ `criteria_count=2`,
   the goal echoed, and an empty scoreboard until evaluated.
4. `eval` with observations `{"s1":{"count":2},"answer":{"citations":["[1]","[2]"]}}`
   → READ `Score: 2/2`, `Done: yes`, two `✓` rows, `unmet=[]`, and a
   "goal met, stop" `next_hint`.
5. Re-eval with `{"s1":{"count":1},"answer":{}}` → READ `Score: 0/2`,
   `Done: no`, `unmet_count=2`, `unmet=[c1,c2]`, one `✗` and one `?` row with
   inspectable reasons, and a ready-to-paste `plan_dryrun` `next_hint`.
6. `{"on_unmet":"resume"}` → re-eval → READ a `run_checkpoint.resume` sketch;
   `{"on_unmet":"refine_question"}` → READ a `query_planner.add_query` sketch
   (same criteria, different next action).
7. Numeric criterion with `gt`/`lt` and `value="3"` → READ numeric coercion;
   with `value="abc"` → READ clean `success=False`; `exists` on a present-but-
   false field vs. an absent field → READ `met` vs. `unmet`/`unknown`.
8. Dotted field `s1.meta.score` and a bare `field` with `context` → READ both
   resolved; an unbound `source` → READ an `unknown` row (not an error).
9. `list` → READ the stored goal rows; `get` → READ its criteria; another
   `set` + `list` → READ two goals; `clear` one → READ it removed, the other kept.
10. `{"goal":{"text":"x","criteria":[]}}`, `{"op":"nope"}`,
    `{"on_unmet":"bogus"}`, malformed JSON → READ clean `success=False`
    errors; `{"max_criteria":1,"max_chars":5}` → READ `truncated=true`;
    `{"op":"clear"}` → READ header reset.
11. `{"list_tabs":true}` → confirm a single gate tab; `{"close_tab":"<id>"}` →
    close loop.

## Owning dept: **media**
Rationale: it is the missing *outcome* capstone of the compose control surface,
beside `capability_match` (select), `step_orderer`/`plan_validate` (order/check),
`handoff_card`/`param_bridge` (bind), `step_check` (per-step verdict),
`run_log`/`failure_recovery` (govern) and `task_board` (progress): it scores the
whole run against its acceptance criteria so an agent stops declaring success
on a partial result. Stdlib, tab-state, no I/O, no new shared helper. Queue rank:
**behind the data-shape and step-gate stack, not first** — media already carries
the deepest queue (`data_profile`, `step_check`, `contract_diff`,
`contract_ledger`, `param_bridge`, `plan_dryrun`, `run_log`, `failure_recovery`,
`context_audit`, `run_checkpoint`), and this is a cheap final verifier that
consumes their verdict snapshots. It sits after `step_check` (whose pass/fail
rows it aggregates) and after `context_audit`, ahead of nothing that it depends
on; distinct from all of them — none scores the final outcome.
