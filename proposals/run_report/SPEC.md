# Proposal: `run_report` (media)

Status: accepted by gate (2026-11-18) — built by dept/media (commit c54ab8f) and merged to main by gate (2026-11-18, merge d9e74dc); live in `apps/run_report/`, checked off in `BATCH-QUEUE.md` and listed in README (123 apps). media-check #7148 per-app CHECK PASS (overall 2/2 apps PASS, branch owned-only PASS; run_report verified via standalone open→execute→READ harness: status=opened, execute success=True op=build outcome=delivered done=True trustworthy=True score=1.0, steps ok=2 failed=0, criteria met=1, 7-line report; scheduler verifier recorded no verifier session — flagged as tooling noise); gate's post-merge `python3 tests/sim_observe.py` (exit 0, all manifests OK, 123-app catalog incl. run_report; full session start / catalog / open→execute→close / write→read roundtrip / terminal echo / garbage feedback all observed) is the final proof. See `proposals/README.md`.

## Purpose (the weakness)

The compose control plane can plan, fan out, collect, score, diagnose, recover
and record a run — but it cannot **tell a human what the run actually
delivered**:

1. **No final deliverable narrative.** `run_log` holds the raw step trace,
   `stage_digest` snapshots the *current* tabs, `goal_gate` scores criteria,
   `criterion_trace` maps criteria to failing steps and `change_scorecard`
   aggregates dev gate flags. None of them produces a compact, human-readable
   "here is what happened, was it trustworthy, and what is still open" report a
   person can read by stepping into the simulator.
2. **Partial runs are reported as success (or failure).** Without a single
   verdict that joins goal_gate's `done`, the step statuses and the red gate
   flags, an agent hands back the last tab's content — so a run that delivered
   two of three criteria reads as done, or a fully green run with one flaky step
   reads as failed. The interpretation is re-derived from `past_actions` every
   turn (VISION.md lens #3).
3. **Waste and residual gaps are lost.** Fetch counts, retry counts, wait time
   and tabs opened are never summarized, and unmet criteria / failed steps are
   not carried into the next run — so the same gap is rediscovered and the same
   budget re-spent next time.
4. **No hand-off from "finished" to "reuse / report / follow up".** A green run
   should hand to `recipe_capture`; residual gaps should hand to `task_board`;
   an external summary should hand to `notify`; a research deliverable should
   hand to `answer_draft`. Nothing chooses among these.

`run_report` is a deterministic, offline **run-retrospective assembler** for
composed runs. Given explicit capped inputs — a goal + criteria (`goal_gate` /
`goal_decompose` shape), a `run_log` report, `step_check` rows, `change_scorecard`
flags, `stage_digest` / `handoff_card` values and optional cost signals
(`run_budget` shape, fetch/retry/wait/tab counts) — it emits a compact capped
`report`, an `outcome` verdict (`delivered` / `partial` / `failed` / `unknown`),
`done`, `trustworthy`, `score`, `residual_gaps`, `cost_signals` and the right
ready-to-paste handoffs. `op=build` assembles from supplied data;
`set`/`list`/`get`/`clear` store named reports in tab state. Stdlib `json`/`re`,
tab-state, no network/file/shell I/O, no execution — it never runs an app or
mutates another tab.

Distinct from `run_log` (raw execution history), `stage_digest` (open-tab
snapshot), `goal_gate` (criteria scoring only), `criterion_trace` (criterion→step
diagnosis), `change_scorecard` (dev gate flags), `handoff_card` (named values),
`answer_review` (research answer gate) and `recipe_capture` (authors a reusable
recipe). No new shared helper.

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "run_report",
    "name": "Run Report",
    "description": (
        "Deterministic offline run-retrospective assembler for composed runs: "
        "join goal_gate criteria, run_log steps, step_check rows and gate flags "
        "into a compact human-readable report with an outcome verdict, "
        "trustworthy/gap/cost summaries and ready-to-paste recipe_capture / "
        "task_board / notify / answer_draft handoffs. Stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "📋",
    "parameters": [
        {"name": "op", "type": "string", "description": "build|set|list|get|clear (default build). build assembles from supplied data; set stores a named report.", "required": False, "default": "build", "enum": ["build", "set", "list", "get", "clear"]},
        {"name": "goal_json", "type": "string", "description": "JSON {text?,criteria?} or goal string (goal_gate/goal_decompose shape). criteria rows {id,condition?,met?}.", "required": False, "default": ""},
        {"name": "run_json", "type": "string", "description": "JSON run_log report {outcome?,steps:[{step,app_id?,status?,summary?}],failures?} (string or native).", "required": False, "default": ""},
        {"name": "steps_json", "type": "string", "description": "Optional JSON list of step_check rows {label,passed?,issues?} to refine per-step status.", "required": False, "default": "[]"},
        {"name": "flags_json", "type": "string", "description": "Optional JSON object of gate flags (change_scorecard shape: {flags?:[{name,status}],ok?}) or a plain name->bool map.", "required": False, "default": "{}"},
        {"name": "values_json", "type": "string", "description": "Optional JSON object of named handoff_card / stage_digest values to include in the deliverables summary.", "required": False, "default": "{}"},
        {"name": "costs_json", "type": "string", "description": "Optional JSON {fetches?,retries?,wait_seconds?,tabs?,spend?,budget?} cost signals.", "required": False, "default": "{}"},
        {"name": "name", "type": "string", "description": "Report name for set/list/get/clear (empty = current).", "required": False, "default": ""},
        {"name": "report_json", "type": "string", "description": "For set: JSON report object stored in tab state.", "required": False},
        {"name": "max_lines", "type": "integer", "description": "Max report lines (5-60, default 24).", "required": False, "default": 24},
        {"name": "max_chars", "type": "integer", "description": "Per line/gap/hint char cap (1-500, default 200).", "required": False, "default": 200},
        {"name": "state_json", "type": "string", "description": "Capped JSON seed/transplant of the report registry; wins over tab state when supplied.", "required": False},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op ran (a failed/partial run report is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "report_name", "type": "string", "description": "Report name (or empty for inline build).", "required": False},
        {"name": "outcome", "type": "string", "description": "delivered|partial|failed|unknown — the joined verdict.", "required": False},
        {"name": "done", "type": "boolean", "description": "True when goal_gate done and no red/denied gate flag.", "required": False},
        {"name": "trustworthy", "type": "boolean", "description": "True when done, no red flags and no drifted plan (when supplied).", "required": False},
        {"name": "score", "type": "number", "description": "Goal score when supplied, else a capped step-pass ratio.", "required": False},
        {"name": "step_counts", "type": "object", "description": "{ok,failed,pending,total} from run_log + step_check.", "required": False},
        {"name": "criteria_counts", "type": "object", "description": "{met,unmet,unknown,total} from goal criteria.", "required": False},
        {"name": "residual_gaps", "type": "list", "description": "Capped unmet criteria, failed steps and red flags with reasons.", "required": False},
        {"name": "gap_count", "type": "integer", "description": "Number of residual gaps retained.", "required": False},
        {"name": "cost_signals", "type": "object", "description": "Capped {fetches,retries,wait_seconds,tabs,spend,budget} summary.", "required": False},
        {"name": "report", "type": "string", "description": "Capped, human-readable multi-line report (Goal/Outcome/Steps/Criteria/Gaps/Cost/Next).", "required": False},
        {"name": "line_count", "type": "integer", "description": "Lines actually emitted.", "required": False},
        {"name": "recipe_hint", "type": "string", "description": "Ready-to-paste recipe_capture params (only when outcome=delivered).", "required": False},
        {"name": "task_hint", "type": "string", "description": "Ready-to-paste task_board.add params for residual gaps.", "required": False},
        {"name": "notify_hint", "type": "string", "description": "Ready-to-paste notify.send params carrying a short external summary.", "required": False},
        {"name": "answer_hint", "type": "string", "description": "Ready-to-paste answer_draft params when the goal looks like a research question.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when lines/rows/gaps/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, missing goal/run, bad cap or unknown op.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that built the report (runner-injected).", "required": False},
        {"name": "state_json", "type": "string", "description": "Full capped JSON report registry; pass back via state_json for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "max_lines", "type": "integer", "label": "Max Lines", "description": "Maximum report lines (5-60).", "required": False, "default": 24},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per line/gap/hint char cap (1-500).", "required": False, "default": 200},
    ],
}
```

## Handler plan (`handler.py`)

- Class `RunReportHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`. No cross-app imports, no core edits, no
  network/file/shell I/O, no execution — it only joins supplied data and emits
  params.
- **State:** named reports live in this app's own tab via `_update_tabs`
  (tab-authoritative — no module global, no #115 instance); `state_json` is an
  explicit seed/transplant for self-tab read-back (the `branch_merge` pattern).
  `set` stores, `list`/`get`/`clear` manage. Harness keys trusted; caps via
  `ctx.get_app_config` (`_app_config_from`) with in-action fallback.
- **Decode (deterministic):** every JSON parameter accepts a JSON string or a
  native list/dict. Goal accepts a plain string or `{text,criteria:[...]}`;
  criteria rows honor an explicit `met` boolean or a `condition`-free `unknown`
  (absence is never a guessed pass). Run steps use `status` in a documented
  pass set (`ok|done|passed|success`), fail set (`fail|failed|error|red`) else
  `pending`; step_check `passed` refines the matching label. Gate flags use
  explicit `status`/bool; `red`/`denied` are failing, absent is unknown (never
  treated as green). All loops bounded by `max_lines`/`max_chars`.
- **Verdict (fixed precedence, documented):** `unknown` when no goal or no run
  steps; else `failed` when all steps failed or goal score is 0; else `partial`
  when any criterion is unmet, any step failed, or any red flag exists; else
  `delivered` when goal `done` is true and no red flag. `done = goal_done and
  no_red_flag`. `trustworthy = done and no_drift (when plan_drift outcome is
  supplied) and no red flag`. `score` = supplied goal score else the capped
  step-pass ratio. No fabricated success.
- **Gaps & cost:** `residual_gaps` = unmet/unknown criteria (with the criterion
  id), failed/pending steps (with the step label), red/denied flags (with the
  flag name), capped and char-limited. `cost_signals` sums only supplied numeric
  fields (fetches/retries/wait_seconds/tabs/spend) and keeps `budget` for a
  spend-vs-budget line — missing fields stay absent, never zero-invented.
- **Report & handoffs:** `report` is a fixed template — `Goal:`, `Outcome:`,
  `Steps: ok/fail/pending`, `Criteria: met/unmet`, `Gaps: <top gaps>`,
  `Cost: <signals>`, `Next: <handoff>` — rendered via `interface.build_interface`
  and `output.truncate_lines` capped to `max_lines`. `recipe_hint` is emitted
  only for `outcome=delivered`; `task_hint` only when gaps exist; `notify_hint`
  always carries a short summary; `answer_hint` only when the goal text carries
  research-intent tokens (compare/explain/what/why/source/evidence), documented
  heuristic, never a guessed deliverable.
- **get_action_summary:**
  `run_report: <op> -> outcome=<verdict> done=<bool> gaps=<n> lines=<l>`.
- **Safety:** deterministic, tab-state only, read-only on other tabs, no
  network/file/shell I/O, no execution, no secrets; bounded lines/rows/gaps/
  chars; never mutates or runs another app, never claims a delivered result from
  unmet criteria or red flags. No new shared helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)

1. `python main.py -s` → select agent → install/enable `run_report`, `run_log`,
   `goal_gate`, `step_check`, `change_scorecard`, `task_board`,
   `recipe_capture`, `notify`, `answer_draft`, `stage_digest`.
2. `{"open_app":"run_report","params":{}}` → READ header + "provide goal_json /
   run_json" hint.
3. `build` with goal "fetch three sources and compare the claims", three
   criteria all `met`, a run_log trace with three `ok` steps, all green gate
   flags, and costs `{fetches:3,retries:0,tabs:5}` → READ `outcome=delivered`,
   `done=true`, `trustworthy=true`, `score=1.0`, `residual_gaps=[]`, a capped
   `report` with all seven template lines, `cost_signals.fetches=3`, and a
   `recipe_hint`; paste into `recipe_capture` → READ accepted.
4. Flip one criterion to `met=false` and one step to `status=failed` → READ
   `outcome=partial`, `done=false`, two `residual_gaps` naming the criterion id
   and step label, `task_hint`; paste into `task_board.add` → READ accepted.
5. All steps failed / goal score 0 → READ `outcome=failed`; remove the goal →
   READ `outcome=unknown`, never a guessed pass.
6. Add a red gate flag to the otherwise-green case → READ `done=false`,
   `trustworthy=false`, the flag named in `residual_gaps`; confirm the flag is
   not treated as green when omitted.
7. Goal text "explain why X changed" with step results → READ an `answer_hint`;
   paste into `answer_draft` → READ accepted. READ `notify_hint`; paste into
   `notify.send` → READ accepted with the short summary.
8. `set` a named report → READ stored; `get` → READ it; `list` → READ it;
   `clear` → READ empty; `build` with no inline data after clear → READ the
   stored report used (offline parity).
9. Edge/error: malformed `goal_json`/`run_json`/`flags_json`/`costs_json`,
   empty goal and run, bad `max_lines`/`max_chars`, unknown op → each READ a
   clean `success=False`; many gaps + `max_lines=5`, `max_chars=6` → READ
   `truncated=true`.
10. `{"list_tabs":true}` → confirm a single run_report tab;
    `{"close_tab":"<id>"}` → close it.

## Owning dept: **media**

Rationale: it is the missing *closeout / hand-off* step of the compose loop,
beside `run_log`, `goal_gate`, `criterion_trace` and `recipe_capture` — offline,
deterministic, tab-state, stdlib, no I/O, no execution, no new shared helper,
emits params only. Queue rank: **first in the media queue** (ahead of the
pending `branch_merge` line) — a composed run currently ends with a pile of
tabs and no human-readable "what did I get, was it trustworthy, what is open",
so the verdict, gaps and cost are re-derived every turn (VISION.md lens #3).
It does not overlap `run_log` (raw trace), `stage_digest` (tab snapshot),
`goal_gate` (scoring), `criterion_trace` (diagnosis), `change_scorecard` (dev
gate flags), `answer_review` (answer gate) or `recipe_capture` (recipe authoring).
Proposed by ideate 2026-11-18.
