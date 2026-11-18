# Proposal: `step_check` (media)

Status: accepted by gate (2026-11-18) — built by dept/media (commit 83761c7; media-check #6754 PASS) and merged to main by gate (2026-11-18, merge ada199e); live in `apps/step_check/`, checked off in `BATCH-QUEUE.md` and listed in README. Gate's post-merge `tests/sim_observe.py` (exit 0, all manifests OK, 89 catalog apps) is the final proof. See `proposals/README.md`.

## Purpose (the weakness)
"Composing existing apps" is where agents are weakest, and the compose stack
still cannot answer a basic runtime question: **did this step's result actually
satisfy what the next step needs?**

1. **All the checks happen before or after the run, not during it.**
   `plan_dryrun` rehearses a whole plan with hand-supplied samples;
   `contract_diff` compares a recorded baseline to an observed shape;
   `plan_validate` checks static step shape. None inspects a *live* step result
   at the moment it arrives, so a missing or retyped key is discovered only when
   step 4 fails — leaving partial staged tabs, the exact failure this stack
   exists to prevent.
2. **`param_bridge` and `handoff_card` move data, they do not assert a
   contract.** `param_bridge` adapts one hop with a `valid` flag on data you
   feed it; `handoff_card.bind` maps named values; neither says "this step is
   not ready to hand off because `rows` is empty or `status` is now a string".
3. **Governance records and reacts, but does not detect.** `run_log` records
   what happened and `failure_recovery` decides what to do after a failure —
   both assume the agent already knows a step went wrong. A quietly wrong result
   (right keys, wrong type/emptiness) sails through.
4. **No human-inspectable per-step verdict.** A person stepping through the
   simulator sees the result tab but not a compact expected-vs-observed verdict
   with a ready-to-paste next action.

`step_check` is a per-agent, tab-state **runtime per-step acceptance gate** for
composed runs: `set` a named expectation
`{required:{key:type}, forbid?, non_empty?, rules?}` for a step label; `check`
an observed result JSON (pasted or merged from a handoff card) into a capped
issues list, a `passed`/`ready` flag, a validated `binding` map, and ready-to-paste
`handoff_card.capture`, `branch_gate.eval` and `run_log.record` params on success
(or a repair hint on failure). Stdlib `json`/`re`, tab-state, no I/O, fully
human-observable in the simulator. Distinct from `plan_dryrun` (pre-run whole-plan
rehearsal), `contract_diff` (baseline-vs-observed drift), `param_bridge`
(one-hop data adaptation), `handoff_card` (value storage) and `failure_recovery`
(post-failure policy). No new shared helper.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "step_check",
    "name": "Step Check",
    "description": (
        "Per-agent tab-state runtime per-step acceptance gate for composed runs: "
        "declare required/forbidden/non-empty keys with types and bounded value "
        "rules, check an observed result into ready/passed, issues and a validated "
        "binding, and emit ready-to-paste handoff/branch/log params. No I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "✅",
    "parameters": [
        {"name": "op", "type": "string", "description": "set|check|list|get|clear (default check).", "required": False, "default": "check", "enum": ["set", "check", "list", "get", "clear"]},
        {"name": "name", "type": "string", "description": "Expectation name (step label) for set/check/get/clear.", "required": False, "default": ""},
        {"name": "expect_json", "type": "string", "description": "JSON object {required:{key:type}, forbid?:[key], non_empty?:[key], rules?:{key:{min?,max?,pattern?}}} for op=set.", "required": False, "default": "{}"},
        {"name": "result_json", "type": "string", "description": "JSON object of the observed step result for op=check (primary input).", "required": False},
        {"name": "context_json", "type": "string", "description": "Optional JSON {field:value} merged from a handoff card for op=check.", "required": False, "default": "{}"},
        {"name": "expectations_state", "type": "string", "description": "Capped JSON seed/transplant of the expectation registry; wins over tab state when supplied.", "required": False},
        {"name": "strict", "type": "boolean", "description": "Missing/retyped/empty/forbidden findings force ready=false (default true).", "required": False, "default": True},
        {"name": "max_expectations", "type": "integer", "description": "Max named expectations retained (1-40).", "required": False, "default": 16},
        {"name": "max_keys", "type": "integer", "description": "Max expectation keys checked (1-100).", "required": False, "default": 30},
        {"name": "max_issues", "type": "integer", "description": "Max issue rows emitted (1-60).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per sketch/reason char cap (1-1000).", "required": False, "default": 240},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the expectation and result parsed and were checked (failures are a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "name", "type": "string", "description": "Expectation name checked.", "required": False},
        {"name": "checked_keys", "type": "integer", "description": "Keys examined.", "required": False},
        {"name": "passed", "type": "boolean", "description": "True when no issue rows were produced.", "required": False},
        {"name": "ready", "type": "boolean", "description": "ready=passed when strict=true; advisory when strict=false.", "required": False},
        {"name": "issues", "type": "list", "description": "Capped [{key, reason, expected, actual}] rows; reason in missing|retyped|empty|forbidden|rule.", "required": False},
        {"name": "binding", "type": "dict", "description": "Validated {key:value} map for passing keys, merged with context_json (ready for handoff_card.capture).", "required": False},
        {"name": "handoff_params", "type": "dict", "description": "Ready-to-paste handoff_card params {op:'capture', name, value:<binding>} (empty when not ready).", "required": False},
        {"name": "branch_params", "type": "dict", "description": "Ready-to-paste branch_gate params {op:'eval', context:<binding>} (empty when not ready).", "required": False},
        {"name": "log_params", "type": "dict", "description": "Ready-to-paste run_log params {op:'record', step, app_id, status, summary} for the checked step.", "required": False},
        {"name": "repair_hint", "type": "string", "description": "Ready-to-paste param_bridge/plan_dryrun fix hint for the top issue (empty when ready).", "required": False},
        {"name": "expectations", "type": "list", "description": "Capped [{name, keys}] rows for op=list.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when expectations/keys/issues/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on unknown name, malformed JSON or bad rule values.", "required": False},
    ],
    "config_schema": [
        {"name": "strict", "type": "boolean", "label": "Strict", "description": "Findings force ready=false (default true).", "required": False, "default": True},
        {"name": "max_expectations", "type": "integer", "label": "Max Expectations", "description": "Maximum named expectations (1-40).", "required": False, "default": 16},
        {"name": "max_keys", "type": "integer", "label": "Max Keys", "description": "Maximum keys checked (1-100).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per sketch char cap (1-1000).", "required": False, "default": 240},
    ],
}
```

## Handler plan (`handler.py`)
- Class `StepCheckHandler(AppHandler)`; imports only
   `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
   No cross-app imports, no core edits, no file/shell/network I/O, no writes to
   other tabs.
- **State:** named expectations are echoed into this app's own tab via
   `_update_tabs` (the `handoff_card`/`branch_gate` tab-authoritative pattern —
   no new #115 global). An explicit `expectations_state` param wins for
   seed/transplant; `op=clear` resets (or drops one `name`). Harness keys
   trusted/injected (#107); caps via `ctx.get_app_config` with an in-action
   fallback.
- **Input:** `op=set` requires a JSON object `expect_json` with a `required` map
   of key → type in `string|integer|number|boolean|list|object`; optional
   `forbid` (list), `non_empty` (list) and `rules` (`{key:{min?,max?,pattern?}}`).
   `op=check` requires a named expectation and a JSON object `result_json`.
   A non-object, an unknown type, a bad regex or non-numeric `min`/`max` is a
   clean `success=False` error. Regex patterns are length-capped and applied to
   a char-capped value (ReDoS lens #109).
- **Check:** for each `required` key, emit an issue when the key is `missing`,
   when its inferred type differs (`number` accepts int/float, `integer` does
   not accept float; booleans checked before ints — the `contract_diff` rule),
   when a `non_empty` key is empty, or when a `rule` bound/pattern fails.
   `forbid` keys present → `forbidden`. `context_json` is merged into `binding`
   but never counted as a result key. `passed = (issues == [])`, `ready =
   passed` under `strict=true`; under `strict=false` issues are advisory and
   `ready = true` so a human can still drive a soft gate.
- **Hand-off:** on ready, `handoff_params = {"op":"capture","name":<name>,
   "value":<binding>}` for `handoff_card`; `branch_params = {"op":"eval",
   "context":<binding>}` for `branch_gate`; `log_params = {"op":"record",
   "step":<name>,"status":"ok","summary":<checked_keys + ' keys checked'>}` for
   `run_log`. On failure these are empty and `repair_hint` points
   `param_bridge`/`plan_dryrun` at the first missing/retyped key.
- **generate_interface:** `interface.build_interface` — header
   `[step_check] (label)`, `Step: <name>  Keys: <k>  Passed: <yes/no>
   Ready: <yes/no>`, capped `key: <reason> expected=<t> actual=<a>` rows and a
   `Next: <handoff_params>` / `Repair: <repair_hint>` hint via
   `output.truncate_lines` (~50 lines). Empty hint:
   `execute with {"op":"set","name":"fetch","expect_json":"{\"required\":{\"success\":\"boolean\",\"status\":\"integer\",\"body\":\"string\"}}"}`.
- **get_action_summary:** `step_check: step=<name> ready=<yes/no> keys=<k> issues=<n>`.
- **Safety:** deterministic, read-only, stdlib only (`json`/`re`); no I/O, no
   writes, no execution, no network, no secrets (values are char-capped and
   echoed only into the validated binding); bounded expectations/keys/issues/
   chars and regex length. Never mutates a tab other than its own. No new shared
   helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `step_check`.
2. `{"open_app":"step_check","params":{}}` → READ header + "Not executed yet"
   hint.
3. `{"op":"set","name":"fetch","expect_json":"{\"required\":{\"success\":\"boolean\",\"status\":\"integer\",\"body\":\"string\"},\"non_empty\":[\"body\"]}"}` →
   READ the expectation listed by `{"op":"list"}`.
4. `{"name":"fetch","result_json":"{\"success\":true,\"status\":200,\"body\":\"ok\"}"}` →
   READ `passed=true`, `ready=true`, `binding` with the three keys, empty
   `issues`, populated `handoff_params`/`branch_params`/`log_params`.
5. Paste those three hand-off sketches into `handoff_card`, `branch_gate` and
   `run_log` → READ the value captured, the branch context evaluated and the
   step recorded (hand-off checks).
6. Drop `status` from the result → READ a `missing` issue, `ready=false`, empty
   hand-offs and a `repair_hint`; retype `status` to `"200"` → READ a `retyped`
   issue (`integer` vs `string`).
7. `body:""` → READ an `empty` issue; add an unexpected `debug` key with
   `forbid:["debug"]` → READ a `forbidden` issue.
8. `{"strict":false}` on a failing result → READ `passed=false` but `ready=true`
   (advisory), no repair hint path change.
9. `{"name":"unknown"}`, `{"result_json":"not json"}`,
   `{"expect_json":"{\"required\":{\"x\":\"bogus\"}}"}` → READ clean
   `success=False` errors.
10. `{"max_keys":1}` / `{"max_issues":1}` on a wider expectation → READ
    `truncated=true` and capped rows; `{"op":"clear"}` → header reset.
11. `{"list_tabs":true}` → confirm `_update_tabs` kept a single check tab;
    `{"close_tab":"<id>"}` → close loop.

## Owning dept: **media**
Rationale: it is the missing runtime gate of the compose loop, beside
`plan_dryrun` (pre-run rehearsal), `contract_diff` (shape drift), `param_bridge`
(one-hop adaptation), `handoff_card` (value storage) and `failure_recovery`
(post-failure policy) — stdlib, tab-state, no I/O, no new shared helper. Queue
rank: **first in the media queue — ahead of `contract_diff` (becomes second),
`contract_ledger` (third), `param_bridge` (fourth) and `plan_dryrun` (fifth)**.
The already-ranked apps make a plan correct on paper and remember its shapes,
but none judges a live step result before the next step consumes it; this is the
cheap in-loop gate that turns those recorded contracts and rehearsals into an
actionable pass/fail with a ready-to-paste next action. Distinct from
`contract_diff` (two shapes compared offline) and `plan_dryrun` (whole plan
rehearsed before execution).
