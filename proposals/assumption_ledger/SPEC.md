# Proposal: `assumption_ledger` (mem)

Status: accepted by gate (2026-11-18) — queued in `queues/mem.md`; not built yet. Queue rank: first in `queues/mem.md`. See `proposals/README.md`.

## Purpose (the weakness)

A composed run is only as valid as the assumptions it silently relies on — yet
the compose stack has **no place to record an assumption, let alone validate
one**. An agent concludes "done=true" on a result that quietly assumed an API
was stable, a file existed, or a source was current; when the assumption is
wrong, the whole answer is wrong and nothing in the tab set says so:

1. **Assumptions are made and forgotten.** `question_intake` records *scope*
   assumptions once at intake to refine an underspecified question; it has no
   lifecycle and never revisits them. Working assumptions declared mid-run
   ("the endpoint is v2", "this CSV has a `score` column") vanish after the next
   context rebuild (VISION.md lens #3).
2. **The verifier scores criteria, not beliefs.** `goal_gate` faithfully scores
   whatever acceptance criteria it is handed, and `goal_decompose` authors those
   criteria from the goal text — but neither knows which assumptions the plan
   depends on, so a run can pass every criterion while resting on an unchecked
   belief.
3. **Disconfirmation is unconnected.** `counterevidence_plan` (net) generates
   challenges for *leading claims*, and `evidence_sufficiency` reports gaps for
   sub-questions; neither tracks an assumption as an object with status
   `open → testing → validated/invalidated`, so the agent cannot tell what is
   still unvalidated at closeout.
4. **Closeout loses the risk.** `run_report` emits `residual_gaps` from criteria
   and steps, but has no assumption input, so invalidated assumptions never
   surface as residual risk and a human in the simulator cannot inspect them.

`assumption_ledger` is a per-agent, tab-authoritative **assumption register with
a validation lifecycle** for composed runs. Ops: `declare` (id, text,
`source_step`?, `impact_if_wrong`, initial `status=open`), `list`, `set_status`
(`open|testing|validated|invalidated` + evidence note), `plan_validation` (for
each `open`/`testing` assumption, emit a ready-to-paste `goal_gate.set` criterion
in the existing check vocabulary, a `counterevidence_plan` leading-claim input,
a `query_reformer`/`web_search` probe and a `step_check`/`param_bridge` shape
check), and `report` (status counts, `blocking` assumptions = `open` or
`invalidated` with a non-empty impact, a `ready` flag, and ready-to-paste
`run_report.residual_gaps` / `goal_gate.capture` / `task_board.add` /
`answer_draft` hedge hints). `clear` resets. Deterministic, stdlib
`json`/`re`/`collections`, tab-state, no filesystem/shell/network I/O — it only
reasons over declared assumptions and emits params.

Distinct from `question_intake` (one-time *scope* assumptions at intake, no
lifecycle), `goal_decompose` (authors criteria, not assumptions),
`goal_gate` (scores criteria, never authors or tracks beliefs),
`counterevidence_plan` (generates disconfirmation queries for claims, no status
model), `evidence_sufficiency` (sub-question coverage, no assumption object),
`criterion_trace` (criterion→evidence mapping, no assumptions), `task_board`
(checklist, no validation), `run_report` (closeout, consumes this app's
`residual_gaps` hint) and `memory_search` (searches past tiers, no ledger). No
new shared helper.

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "assumption_ledger",
    "name": "Assumption Ledger",
    "description": (
        "Per-agent tab-state assumption register for composed runs: declare "
        "working assumptions with an impact-if-wrong note, move them through "
        "open/testing/validated/invalidated, plan validation criteria and "
        "disconfirmation probes for the open ones, and report blocking "
        "assumptions plus ready-to-paste goal_gate / counterevidence_plan / "
        "query_reformer / run_report / task_board / answer_draft handoffs. "
        "Stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "📌",
    "parameters": [
        {"name": "op", "type": "string", "description": "declare|list|set_status|plan_validation|report|clear (default report).", "required": False, "default": "report", "enum": ["declare", "list", "set_status", "plan_validation", "report", "clear"]},
        {"name": "name", "type": "string", "description": "Ledger name (default 'default').", "required": False, "default": "default"},
        {"name": "assumptions_json", "type": "string", "description": "JSON list of {id,text,source_step?,impact_if_wrong?,status?,evidence?} to seed/report inline; a JSON string is also accepted.", "required": False, "default": "[]"},
        {"name": "id", "type": "string", "description": "Assumption id for declare/set_status (1-40 chars, stable).", "required": False, "default": ""},
        {"name": "text", "type": "string", "description": "Assumption text for declare (<=600 chars).", "required": False, "default": ""},
        {"name": "source_step", "type": "string", "description": "Optional producing step/label that relies on the assumption (declare).", "required": False, "default": ""},
        {"name": "impact_if_wrong", "type": "string", "description": "What breaks if the assumption is false (declare); non-empty makes it blocking.", "required": False, "default": ""},
        {"name": "status", "type": "string", "description": "open|testing|validated|invalidated for set_status.", "required": False, "default": "open", "enum": ["open", "testing", "validated", "invalidated"]},
        {"name": "evidence", "type": "string", "description": "Evidence note recorded with set_status (<= max_chars).", "required": False, "default": ""},
        {"name": "field", "type": "string", "description": "Optional field name the criterion should test; derived from text when omitted.", "required": False, "default": ""},
        {"name": "max_assumptions", "type": "integer", "description": "Max assumptions held/emitted (1-40, default 20).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per text/evidence/hint char cap (1-500, default 200).", "required": False, "default": 200},
        {"name": "state_json", "type": "string", "description": "Capped JSON seed/transplant of the ledger registry; wins over tab state when supplied.", "required": False},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op ran (blocking assumptions are a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "name", "type": "string", "description": "Ledger name used/affected.", "required": False},
        {"name": "assumption_count", "type": "integer", "description": "Assumptions in the ledger after the op.", "required": False},
        {"name": "status_counts", "type": "object", "description": "Counts by fixed status {open,testing,validated,invalidated}.", "required": False},
        {"name": "open_count", "type": "integer", "description": "Assumptions with status open (subset of status_counts).", "required": False},
        {"name": "blocking_count", "type": "integer", "description": "Open/invalidated assumptions with a non-empty impact_if_wrong.", "required": False},
        {"name": "ready", "type": "boolean", "description": "True when no blocking assumptions remain.", "required": False},
        {"name": "assumptions", "type": "list", "description": "Capped [{id,text,source_step,impact_if_wrong,status,evidence}] rows.", "required": False},
        {"name": "blocking", "type": "list", "description": "Capped [{id,text,status,impact_if_wrong}] rows.", "required": False},
        {"name": "criteria_hint", "type": "string", "description": "Ready-to-paste goal_gate.set params: one checkable criterion per open assumption.", "required": False},
        {"name": "counterevidence_hint", "type": "string", "description": "Ready-to-paste counterevidence_plan params using each open assumption as a leading claim.", "required": False},
        {"name": "search_hint", "type": "string", "description": "Ready-to-paste query_reformer / web_search probe params per open assumption.", "required": False},
        {"name": "check_hint", "type": "string", "description": "Ready-to-paste step_check / param_bridge shape-check params for the assumption's field.", "required": False},
        {"name": "report_hint", "type": "string", "description": "Ready-to-paste run_report params with blocking assumptions as residual_gaps.", "required": False},
        {"name": "task_hint", "type": "string", "description": "Ready-to-paste task_board.add params to validate each blocking assumption.", "required": False},
        {"name": "answer_hint", "type": "string", "description": "Ready-to-paste answer_draft hedge guidance when any assumption is invalidated.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, duplicate id, bad status/caps or unknown op.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent owning the ledger (runner-injected).", "required": False},
        {"name": "state_json", "type": "string", "description": "Full capped JSON ledger registry; pass back via state_json for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "max_assumptions", "type": "integer", "label": "Max Assumptions", "description": "Maximum assumptions held/emitted (1-40).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per text/evidence/hint char cap (1-500).", "required": False, "default": 200},
    ],
}
```

## Handler plan (`handler.py`)

- Class `AssumptionLedgerHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`/`collections`. No cross-app imports, no core edits, no
  file/shell/network I/O — it only reasons over declared assumptions and emits
  params.
- **State:** named ledgers + last report live in this app's own tab via
  `_update_tabs` (tab-authoritative — no module global, no #115 instance, same
  pattern as `task_board` / `goal_decompose`); `state_json` is an explicit
  seed/transplant for self-tab read-back. `assumptions_json` supplies an inline
  registry for a stateless `report`/`plan_validation` path; `list` re-reads via
  the injected context; `clear` resets. Harness keys trusted; caps via
  `ctx.get_app_config` (`_app_config_from`) with in-action fallback.
- **Ops (deterministic):** `declare` validates a stable `id` (regex
  `^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$`, reject duplicate), caps text/impact/source,
  seeds `status=open` and empty `evidence`; `set_status` moves to one of the four
  fixed statuses with a capped evidence note (unknown status → clean
  `success=False`); `list` renders stored rows; `report` and `plan_validation`
  compute over either `assumptions_json` or the tab registry; `clear` empties.
- **Validation planning (fixed vocabulary, never invents numbers):** for each
  `open`/`testing` assumption, derive a `field` from the explicit `field` param
  or from tokens after fixed cue words (`has|is|exists|contains|returns|equals`)
  in the text, else `<TODO>`. Emit one `goal_gate.set` criterion per assumption
  using only the existing check vocabulary — `exists` when no field is known,
  `non_empty`/`contains` with a `<TODO>` value otherwise — with a stable
  `criterion_id` from the assumption id. `counterevidence_hint` uses the
  assumption text verbatim as a leading claim for `counterevidence_plan`;
  `search_hint` is a `query_reformer`/`web_search` probe; `check_hint` is a
  `step_check`/`param_bridge` shape check for the derived field. Absence of a
  cue never fabricates a value — `<TODO>` means the human/agent must fill it.
- **Blocking & readiness (fixed):** `blocking` = assumptions with status
  `open` or `invalidated` AND a non-empty `impact_if_wrong`; `ready =
  (blocking_count == 0)`. `status_counts` always includes all four keys (zeros
  included). An invalidated assumption additionally injects a hedge line into
  `answer_hint` ("this conclusion assumed X, which was invalidated"). `report`
  maps blocking rows into a `run_report`-shaped `residual_gaps` hint and a
  `task_board.add` line per row — never mutating those apps.
- **generate_interface:** `interface.build_interface` — header
  `[assumption_ledger] (label)`, line
  `Assumptions: <n>  Open: <o>  Testing: <t>  Validated: <v>  Invalidated: <i>  Blocking: <b>  Ready: <bool>`,
  capped `<id> <status> <text>` rows (blocking rows first) and capped
  `Blocking:` / `Next:` lines via `output.truncate_lines` (~50 lines). Empty
  hint: `execute with {"op":"declare","id":"api_v2","text":"endpoint is v2",
  "impact_if_wrong":"all fetches 404"}`.
- **get_action_summary:**
  `assumption_ledger: <op> -> assumptions=<n> blocking=<b> ready=<bool>`.
- **Safety:** deterministic, tab-state only, read-only on other tabs, no
  network/file/shell I/O, no execution, no secrets; bounded rows/chars; never
  mutates or runs another app, never asserts an assumption is true. No new shared
  helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)

1. `python main.py -s` → select agent → install/enable `assumption_ledger`,
   `question_intake`, `goal_gate`, `goal_decompose`, `counterevidence_plan`,
   `query_reformer`, `web_search`, `step_check`, `param_bridge`, `run_report`,
   `task_board`, `answer_draft`.
2. `{"open_app":"assumption_ledger","params":{}}` → READ header + "declare an
   assumption" hint.
3. `declare` id `api_v2`, text `the endpoint is /v2`, `source_step=fetch1`,
   `impact_if_wrong="all downstream fetches 404"` → READ it stored with
   `status=open`; `declare` a second one with no impact → READ stored; `list` →
   READ both re-read from the tab.
4. `plan_validation` → READ one `criteria_hint` criterion for `api_v2` in
   goal_gate vocabulary (`exists`/`contains` with `<TODO>` when no field cue),
   plus `counterevidence_hint`, `search_hint`, `check_hint`. Paste
   `criteria_hint` into `goal_gate.set` → READ accepted; paste
   `counterevidence_hint` into `counterevidence_plan` → READ accepted; paste
   `search_hint` into `query_reformer` / `web_search` → READ accepted.
5. `report` → READ `blocking_count=1` (the with-impact assumption),
   `ready=false`, a `blocking` row, `report_hint` with it as a `residual_gap`,
   and `task_hint`. Paste `task_hint` into `task_board.add` → READ accepted;
   paste `report_hint` into `run_report` → READ accepted params.
6. `set_status` `api_v2` → `validated` with a confirming evidence note →
   `report` → READ `blocking_count=0`, `ready=true`, no `answer_hint` hedge.
7. `declare` a third assumption and `set_status` it `invalidated` with an
   impact → `report` → READ it in `blocking`, `ready=false`, and an
   `answer_hint` hedge naming it; paste `answer_hint` into `answer_draft` →
   READ accepted hedge guidance.
8. Edge/error: malformed `assumptions_json`, duplicate id, bad `status`/caps,
   unknown op, id longer than 40 chars → each READ a clean `success=False`;
   long text list + `max_assumptions=1`, `max_chars=6` → READ `truncated=true`.
9. Seed via `assumptions_json` and `report` → READ the same blocking/ready
   result as the tab-backed path (offline parity); `clear` → READ empty;
   `{"list_tabs":true}` → confirm a single assumption_ledger tab;
   `{"close_tab":"<id>"}` → close it.

## Owning dept: **mem**

Rationale: it is the missing *belief-validity* layer of the compose loop, beside
the plan/progress/agent-bus apps mem already owns — per-agent tab-state,
deterministic, stdlib, no I/O, no execution, no new shared helper, emits params
only. Queue rank: **first in the mem queue** — mem currently has no unchecked
pending apps, and every composed run silently relies on assumptions that no
existing app records or validates, so closeout can report `done=true` on a
result resting on an unchecked belief (VISION.md lens #3 re-derives by eye, and
"safe by default" wants residual risks visible). It does not overlap
`question_intake` (one-time scope assumptions), `goal_decompose` / `goal_gate`
(criteria authoring/scoring), `counterevidence_plan` (claim challenges, no
status lifecycle), `evidence_sufficiency` (sub-question coverage),
`criterion_trace` (criterion→evidence), `task_board` (checklist), `run_report`
(closeout) or `memory_search` (past tiers). Proposed by ideate 2026-11-18.
