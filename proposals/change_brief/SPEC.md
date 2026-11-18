# Proposal: `change_brief` (dev)

Status: accepted by gate (2026-11-18) — built by dept/dev (commit f671064) and merged to main by gate (2026-11-18, merge 492cd58); live in `apps/change_brief/`, checked off in `BATCH-QUEUE.md` and listed in README (127 apps). dev-check #7175 per-app CHECK PASS (both dev apps contract-compliant, manifests parse, app_id==dir, handler contract OK, owned-paths clean; sim exit 0; scheduler verifier recorded no verifier session — mechanical false-FAIL tooling noise); gate's post-merge `python3 tests/sim_observe.py` (exit 0, all 127 manifests OK, 127-app catalog incl. change_brief; full session start / catalog / open→execute→close / write→read roundtrip / terminal echo / garbage feedback all observed, OBSERVE SESSION COMPLETE) is the final proof. Observed: assemble verdict=ready_to_review (changes=3, impact=1, tests=2, gates=3, untested=0), five-section brief with high/low risk rows, ready-to-paste commit_message/change_scorecard/run_report handoffs, untested→needs_tests, red-test/regression/failed-gate → blocked, bad-json/empty/bad-op clean errors, caps + clear, single tab. See `proposals/README.md`.

## Purpose (the weakness)

The coding loop can orient, diagnose, plan, patch, scan, test, gate and commit a
change — but it cannot produce **one review-ready packet for the change**:

1. **The evidence is scattered across a dozen tabs.** `diff_review` reviews the
   diff, `scope_guard` checks file membership, `change_impact` /
   `call_site_audit` list affected symbols/callers, `test_report` /
   `regression_proof` carry test evidence, and `change_scorecard` aggregates gate
   flags. None joins them into "what changed, why, how it was verified, what is
   still risky", so the agent re-reads and re-summarizes every turn (VISION.md
   lens #3).
2. **There is no verdict a human can inspect.** A person stepping into the
   simulator sees a wall of scanner tabs and no compact scope → impact →
   verification → risks table. The human-drivability rule fails exactly where a
   reviewer needs to decide whether the change is ready.
3. **Gating sees only its own input.** `change_scorecard` scores gate flags but
   has no diff scope or test evidence; `commit_message` writes a commit message
   but not a review packet; `handoff_card` is a generic value store. A run can be
   "green" on gates while an impacted public symbol has no test, and nobody says
   so in one place.
4. **Downstream compose apps have no change-summary producer.** `run_report`,
   `recipe_capture`, `notify` and `answer_draft` need a compact change summary;
   today each re-derives it from raw tabs or omits it.

`change_brief` is a deterministic, offline **change-review packet assembler** for
the coding loop. From capped `diff_json` (`{path,added?,removed?,hunks?}` —
`diff_review` / `scope_guard` shape), `impact_json`
(`{symbol,path?,callers?,kind?}` — `change_impact` / `call_site_audit` shape),
`tests_json` (`{name,status,reason?}` — `test_report` shape), `gates_json`
(`{name,verdict,severity?,reason?}` — `change_scorecard` / `sast_scan` shape), an
optional `regression_json` (`verified` flag — `regression_proof` shape) and a
free-text `why`, it emits capped `changes` rows with a fixed risk heuristic
(config/auth/migration/secret/path keywords → high, test files → low, else
medium), a deterministic `verdict` (`ready_to_review` / `needs_tests` /
`needs_gates` / `blocked` / `unknown`) with a reason, `untested_symbols`
(impacted symbols with no matching test-name token), `failed_gates`,
`residual_risks`, counts, a compact `brief` (Summary / Scope / Impact /
Verification / Risks) and ready-to-paste `commit_message` / `change_scorecard` /
`run_report` / `test_selector`|`test_scaffold` params. `op=assemble` scores
supplied data; `list` / `clear` manage named briefs in tab state. Stdlib
`json`/`re`/`collections`, offline, tab-state, no network/file/shell I/O, no
execution (paths are data, never read) — it only reasons over supplied evidence
and emits params.

Distinct from `diff_review` (one diff, no cross-evidence packet),
`change_scorecard` (gate flags only), `commit_message` (commit message only),
`scope_guard` (file membership), `change_impact` / `call_site_audit` (one
symbol's callers), `test_report` / `regression_proof` (test evidence only),
`handoff_card` (generic store), `run_report` (compose-run retrospective, not a
code change) and `repo_map` (layout, not a change brief). No new shared helper.

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "change_brief",
    "name": "Change Brief",
    "description": (
        "Deterministic offline change-review packet assembler for the coding "
        "loop: join a capped diff, call-site impact, test results and gate "
        "verdicts with a free-text why into a compact review brief with fixed "
        "risk heuristics, untested symbols, failed gates, residual risks and "
        "ready-to-paste commit_message / change_scorecard / run_report / "
        "test_selector handoffs. Stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "📝",
    "parameters": [
        {"name": "op", "type": "string", "description": "assemble|list|clear (default assemble).", "required": False, "default": "assemble", "enum": ["assemble", "list", "clear"]},
        {"name": "name", "type": "string", "description": "Brief name for assemble/list/clear (default 'default').", "required": False, "default": "default"},
        {"name": "why", "type": "string", "description": "Free-text intent of the change (<=600 chars) — the Summary section.", "required": False, "default": ""},
        {"name": "diff_json", "type": "string", "description": "JSON list of {path,added?,removed?,hunks?} (diff_review/scope_guard shape).", "required": False, "default": "[]"},
        {"name": "impact_json", "type": "string", "description": "JSON list of {symbol,path?,callers?,kind?} (change_impact/call_site_audit shape).", "required": False, "default": "[]"},
        {"name": "tests_json", "type": "string", "description": "JSON list of {name,status,reason?} (test_report shape).", "required": False, "default": "[]"},
        {"name": "gates_json", "type": "string", "description": "JSON list of {name,verdict,severity?,reason?} (change_scorecard/sast_scan shape).", "required": False, "default": "[]"},
        {"name": "regression_json", "type": "string", "description": "Optional regression_proof-shaped {verified?,proven?,reason?}; verified=false blocks.", "required": False, "default": ""},
        {"name": "required_gates", "type": "string", "description": "Comma-separated gate names expected to be present (default 'lint,tests,secret'); missing ones => needs_gates.", "required": False, "default": "lint,tests,secret"},
        {"name": "max_changes", "type": "integer", "description": "Max diff/impact rows (1-40, default 20).", "required": False, "default": 20},
        {"name": "max_tests", "type": "integer", "description": "Max test rows consumed (1-60, default 30).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "description": "Per path/reason/hint char cap (1-500, default 200).", "required": False, "default": 200},
        {"name": "state_json", "type": "string", "description": "Capped JSON seed/transplant of the brief registry; wins over tab state when supplied.", "required": False},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op ran (a blocked/needs_* verdict is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "name", "type": "string", "description": "Brief name used/affected.", "required": False},
        {"name": "verdict", "type": "string", "description": "ready_to_review|needs_tests|needs_gates|blocked|unknown.", "required": True},
        {"name": "reason", "type": "string", "description": "Fixed reason for the verdict.", "required": False},
        {"name": "change_count", "type": "integer", "description": "Diff rows summarized.", "required": False},
        {"name": "impact_count", "type": "integer", "description": "Impacted symbols summarized.", "required": False},
        {"name": "test_count", "type": "integer", "description": "Test rows consumed.", "required": False},
        {"name": "gate_count", "type": "integer", "description": "Gate verdicts consumed.", "required": False},
        {"name": "failed_count", "type": "integer", "description": "Gates with a failing verdict.", "required": False},
        {"name": "untested_count", "type": "integer", "description": "Impacted symbols with no matching test.", "required": False},
        {"name": "changes", "type": "list", "description": "Capped [{path,added,removed,risk,reason}] rows.", "required": False},
        {"name": "untested_symbols", "type": "list", "description": "Capped [{symbol,path,reason}] rows.", "required": False},
        {"name": "failed_gates", "type": "list", "description": "Capped [{name,verdict,severity,reason}] rows.", "required": False},
        {"name": "residual_risks", "type": "list", "description": "Capped [{item,severity,reason}] rows (high-risk paths, red tests, failed gates).", "required": False},
        {"name": "brief", "type": "string", "description": "Capped review packet: Summary/Scope/Impact/Verification/Risks/Verdict.", "required": False},
        {"name": "commit_hint", "type": "string", "description": "Ready-to-paste commit_message params from why + scope.", "required": False},
        {"name": "scorecard_hint", "type": "string", "description": "Ready-to-paste change_scorecard params from gate rows.", "required": False},
        {"name": "report_hint", "type": "string", "description": "Ready-to-paste run_report params sketch from the verdict and risks.", "required": False},
        {"name": "test_hints", "type": "string", "description": "Ready-to-paste test_selector/test_scaffold params for untested symbols, one per line.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, bad op/caps or all-empty evidence.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that assembled the brief (runner-injected).", "required": False},
        {"name": "state_json", "type": "string", "description": "Full capped brief registry; pass back via state_json for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "required_gates", "type": "string", "label": "Required Gates", "description": "Comma-separated gate names expected to be present.", "required": False, "default": "lint,tests,secret"},
        {"name": "max_changes", "type": "integer", "label": "Max Changes", "description": "Max diff/impact rows (1-40).", "required": False, "default": 20},
        {"name": "max_tests", "type": "integer", "label": "Max Tests", "description": "Max test rows (1-60).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per path/reason/hint char cap (1-500).", "required": False, "default": 200},
    ],
}
```

## Handler plan (`handler.py`)

- Class `ChangeBriefHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`/`collections`. No cross-app imports, no core edits, no
  file/shell/network I/O, no execution — `path` strings are data only (never
  resolved or read). It only reasons over supplied evidence and emits params.
- **State:** named briefs + last report live in this app's own tab via
  `_update_tabs` (tab-authoritative — no module global, no #115 instance);
  `state_json` is an explicit seed/transplant for self-tab read-back (the
  `replan` / `repo_map` pattern). `op=list` re-reads via the injected context,
  `op=clear` resets. Harness keys trusted; caps/required gates via
  `ctx.get_app_config` (`_app_config_from`) with in-action fallback.
- **Decode & classify (deterministic):** every `*_json` accepts a JSON string
  or an already-decoded list/dict. For each diff row, `risk` comes from a fixed,
  documented keyword table over the path (`auth|credential|secret|token` →
  high, `config|settings|migration|schema` → high, `test|spec_` → low, else
  medium); `added`/`removed` are counted from the supplied ints (never guessed).
  High-risk paths and failing tests/gates are mirrored into `residual_risks`
  with fixed reasons. All loops bounded by `max_changes` / `max_tests`.
- **Untested symbols:** for each impacted symbol, match its name (and path stem)
  as a word token against test `name`s; no match → `untested_symbols` with a
  fixed reason. This is a *coverage hint*, not a coverage measurement (that is
  `test_coverage_map`); it never claims a test exists.
- **Verdict (fixed precedence):** `unknown` if all evidence inputs are empty;
  else `blocked` if any gate verdict is fail/deny with severity high or an
  optional `regression_json.verified` is false; else `needs_tests` if any
  `untested_symbols` or any test status red/fail/error; else `needs_gates` if
  any `required_gates` name is absent from `gates_json`; else
  `ready_to_review`. `reason` is a fixed short string for each branch. A
  `ready_to_review` verdict is still a review packet, not a claim that the code
  is correct.
- **Handoffs:** `brief` renders five capped sections from the classified rows;
  `commit_hint` is a pasted `commit_message` payload from `why` + changed paths;
  `scorecard_hint` is a `change_scorecard` payload from gate rows;
  `report_hint` is a `run_report`/compose sketch from verdict + risks;
  `test_hints` is one `test_selector` (or `test_scaffold` when no existing test
  name matches) param line per untested symbol.
- **generate_interface:** `interface.build_interface` — header `[change_brief]
  (label)`, line `Verdict: <verdict> — <reason>`, counts line
  `Changes: <c>  Impact: <i>  Tests: <t>  Gates: <g>  Failed: <f>  Untested: <u>`,
  capped risk/untested/failed rows and a `Next:` line via
  `output.truncate_lines` (~50 lines). Empty hint: `execute with
  {"diff_json":[{path,added,removed}],"why":"..."}`.
- **get_action_summary:** `change_brief: <op> -> verdict=<verdict> changes=<c> untested=<u>`.
- **Safety:** deterministic, tab-state only, read-only on other tabs, no
  network/file/shell I/O, no execution, no secrets; bounded rows/chars; never
  mutates or runs another app, never asserts code correctness. No new shared
  helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)

1. `python main.py -s` → select agent → install/enable `change_brief`,
   `diff_review`, `scope_guard`, `change_impact`, `test_report`,
   `regression_proof`, `change_scorecard`, `commit_message`, `run_report`,
   `test_selector`, `test_scaffold`.
2. `{"open_app":"change_brief","params":{}}` → READ header + "provide evidence"
   hint.
3. `assemble` with `why="fix auth token refresh"`, diff of three files
   (`src/auth.py`, `src/config.py`, `tests/test_auth.py`), `impact_json` naming
   `refresh_token`, tests all green and `gates_json` with lint/tests/secret pass
   → READ `verdict=ready_to_review`, `change_count=3`, risk rows (auth/config
   high, test low), `brief` with all five sections and no untested symbols.
4. READ `commit_hint`; paste into `commit_message` → READ accepted. READ
   `scorecard_hint`; paste into `change_scorecard` → READ accepted. READ
   `report_hint`; paste into `run_report` → READ accepted params.
5. Add an impacted symbol `rotate_key` with no matching test → READ
   `untested_count=1`, `verdict=needs_tests`, a `test_hints` line naming it;
   paste that line into `test_selector` → READ accepted (and into
   `test_scaffold` → READ accepted).
6. Flip one test to `status=fail` → READ `residual_risks` row and `verdict`
   unchanged `needs_tests` with the red-test reason; add
   `regression_json={"verified":false}` → READ `verdict=blocked`.
7. Add `gates_json` with a `secret_scan` verdict `fail` severity `high` → READ
   `failed_gates` row and `verdict=blocked` (precedence over needs_tests);
   omit `required_gates` names entirely with otherwise green evidence → READ
   `verdict=needs_gates`.
8. Edge/error: malformed JSON, bad `op`/`required_gates`/caps, all evidence empty
   → each READ a clean `success=False` or `verdict=unknown`; `max_changes=1`,
   `max_tests=1`, `max_chars=6` → READ `truncated=true`.
9. `list` → READ the stored brief re-read from the tab; `clear` → READ empty;
   `{"list_tabs":true}` → confirm a single change_brief tab;
   `{"close_tab":"<id>"}` → close it.

## Owning dept: **dev**

Rationale: it is the missing *review-packet* step of the coding loop, beside the
diff/impact/test/gate apps dev already owns — offline, deterministic, tab-state,
stdlib, no I/O (paths are data only), no execution, no new shared helper, emits
params only. Queue rank: **second in the dev queue**, behind the pending
`failure_cluster` line (failure grouping turns "12 red tests" into one bug;
this app turns the whole change's scattered evidence into one reviewable
verdict — complementary, and both remove per-turn re-summarization, VISION.md
lens #3). It does not overlap `diff_review` (one diff), `change_scorecard` (gate
flags), `commit_message` (message only), `scope_guard` (file membership),
`change_impact` / `call_site_audit` (one symbol), `test_report` /
`regression_proof` (test evidence), `handoff_card` (generic store) or `run_report`
(compose-run closeout). Proposed by ideate 2026-11-18.
