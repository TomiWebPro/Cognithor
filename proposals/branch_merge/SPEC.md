# Proposal: `branch_merge` (media)

Status: accepted by gate (2026-11-18) — built by dept/media (commit 5db022b) and merged to main by gate (2026-11-18, merge a9f0eaf); live in `apps/branch_merge/`, checked off in `BATCH-QUEUE.md` and listed in README (121 apps). media-check #7081 per-app CHECK PASS (branch_merge verified via standalone open→execute→READ harness; scheduler verifier recorded no verifier session — flagged as tooling noise); gate's post-merge `python3 tests/sim_observe.py` (exit 0, all 121 manifests OK, 121-app catalog incl. branch_merge; full session start / catalog / open→execute→close / write→read roundtrip / terminal echo / garbage feedback all observed) is the final proof. See `proposals/README.md`.

## Purpose (the weakness)

The compose control plane can fan work out, but it cannot **bring conflicting
results back together**:

1. **Fan-out has a collect step but no reconcile step.** `parallel_planner`
   computes dependency waves and write-write hazards, `workflow` fans steps out
   into staged tabs, and `stage_digest` collects a compact per-tab status/result
   digest. What it does not do is decide what the *authoritative* result is when
   two branches answer the same field differently. `stage_digest` summarizes;
   it never resolves.
2. **The last writer wins silently.** In a fanned-out run, branch A may report
   `verdict: supported` and branch B `verdict: refuted` for the same claim, or
   two reviewers may return different `severity` values. Today the agent
   eyeballs N tabs and picks one, or simply uses whichever tab was rendered
   last — no strategy, no conflict record, no audit trail a human can inspect.
3. **Conflicts are re-argued every turn.** Because nothing persists the merge,
   the agent re-reads the branch tabs and re-argues the same disagreement on
   each context rebuild (VISION.md lens #3 — every wasted token is paid on
   EVERY turn), and a downstream `answer_draft` / `change_scorecard` can be
   built from a value that was never chosen deliberately.
4. **There is no "unresolved" signal.** `branch_gate` routes a single flow; it
   has no join. When consensus is impossible, nothing says "no winner, here are
   the competing values, supply a default or a policy" — so a fabricated
   winner is chosen or the run stalls.

`branch_merge` is a deterministic, read-only **post-run branch-result
reconciler** for composed runs. Given a capped `branches_json` list
(`{label, app_id?, status?, result?}` — the `stage_digest` / `run_log` shape)
and an optional `fields_json` list of field rules
(`{name, source_path?, strategy?, required?, default?, priority?}`), it selects
successful branches, gathers each field's values with provenance (which branch
said what), applies a fixed `strategy` (`all_agree` / `majority` /
`first_success` / `by_label` / `prefer` / `union`) and emits a `merged_json`
value map, capped `conflicts` rows `{field, values, strategy, resolved,
winner_label?, reason}`, an `unresolved` list, counts, a `ready` flag (no
unresolved conflict and at least one successful branch), and ready-to-paste
handoffs to `handoff_card.capture`, `param_bridge`, `answer_draft` and
`change_scorecard`. With no `fields_json`, it auto-detects the union of
top-level result keys across successful branches. `op=merge` scores supplied
data; `op=set`/`run`/`list`/`clear` manage named snapshots in tab state. Stdlib
`json`/`re`/`collections`, tab-state, no network/file/shell I/O, no execution
— it only reasons over supplied results and emits params.

Distinct from `parallel_planner` (pre-run wave planning and write-hazard
detection, no result reconciliation), `stage_digest` (collects/digests finished
tabs, never picks a winner), `data_join` (row-set join on a key, not field-wise
consensus over branch outputs), `claim_verdict` (weighs evidence stances for a
claim, not parallel branch results), `branch_gate` (routes before execution),
`answer_draft` (composes prose from claimed evidence) and `change_scorecard`
(aggregates gate flags, not branch results). No new shared helper.

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "branch_merge",
    "name": "Branch Merge",
    "description": (
        "Deterministic offline post-run branch-result reconciler for composed "
        "runs: gather each field's values from successful branches with "
        "provenance, resolve conflicts by a declared strategy (all_agree / "
        "majority / first_success / by_label / prefer / union), emit a merged "
        "value map with a conflict audit trail, an unresolved list, a ready "
        "flag and ready-to-paste handoff_card / param_bridge / answer_draft / "
        "change_scorecard params. Stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧬",
    "parameters": [
        {"name": "op", "type": "string", "description": "merge|set|run|list|clear (default merge). merge reconciles supplied branches; set stores a named snapshot; run re-reconciles stored data.", "required": False, "default": "merge", "enum": ["merge", "set", "run", "list", "clear"]},
        {"name": "branches_json", "type": "string", "description": "JSON list of {label,app_id?,status?,result?} (stage_digest/run_log shape). A JSON string is also accepted.", "required": False, "default": "[]"},
        {"name": "fields_json", "type": "string", "description": "Optional JSON list of {name,source_path?,strategy?,required?,default?,priority?,labels?} field rules. When empty, the union of top-level result keys is used.", "required": False, "default": "[]"},
        {"name": "strategy", "type": "string", "description": "Default strategy for fields that omit one: all_agree|majority|first_success|by_label|prefer|union (default all_agree).", "required": False, "default": "all_agree", "enum": ["all_agree", "majority", "first_success", "by_label", "prefer", "union"]},
        {"name": "success_statuses", "type": "string", "description": "Comma-separated branch status values counted as success (default 'ok,done,success,passed'); a branch with no status counts as success.", "required": False, "default": "ok,done,success,passed"},
        {"name": "snapshot", "type": "string", "description": "For set: JSON {name?,branches,fields?,strategy?,success_statuses?} stored in tab state.", "required": False},
        {"name": "name", "type": "string", "description": "Snapshot name for set/run/list/clear (empty = current).", "required": False, "default": ""},
        {"name": "state_json", "type": "string", "description": "Capped JSON seed/transplant of the snapshot registry {snapshots,current}; wins over tab state when supplied.", "required": False},
        {"name": "max_branches", "type": "integer", "description": "Max branches consumed (1-20, default 8).", "required": False, "default": 8},
        {"name": "max_fields", "type": "integer", "description": "Max fields reconciled (1-40, default 16).", "required": False, "default": 16},
        {"name": "max_chars", "type": "integer", "description": "Per reason/path/hint char cap (1-500, default 200).", "required": False, "default": 200},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op ran (a conflicted/unresolved merge is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "snapshot_name", "type": "string", "description": "Snapshot reconciled (or empty for inline merge).", "required": False},
        {"name": "branch_count", "type": "integer", "description": "Branches consumed.", "required": False},
        {"name": "success_count", "type": "integer", "description": "Branches counted as successful.", "required": False},
        {"name": "field_count", "type": "integer", "description": "Fields reconciled.", "required": False},
        {"name": "conflict_count", "type": "integer", "description": "Fields with more than one distinct value.", "required": False},
        {"name": "resolved_count", "type": "integer", "description": "Conflicts resolved by a strategy.", "required": False},
        {"name": "ready", "type": "boolean", "description": "True when >=1 successful branch and no unresolved required field.", "required": True},
        {"name": "merged_json", "type": "string", "description": "Capped JSON {field: value} map of the chosen authoritative values.", "required": False},
        {"name": "conflicts", "type": "list", "description": "Capped [{field,values:[{label,value}],strategy,resolved,winner_label?,reason}] rows, one per conflicted field.", "required": False},
        {"name": "unresolved", "type": "list", "description": "Capped field names with no consensus and no explicit default (never a fabricated winner).", "required": False},
        {"name": "failed_labels", "type": "list", "description": "Capped labels of excluded (failed) branches.", "required": False},
        {"name": "card_hint", "type": "string", "description": "Ready-to-paste handoff_card.capture params for merged scalar fields.", "required": False},
        {"name": "bridge_hint", "type": "string", "description": "Ready-to-paste param_bridge source_json for the merged result object.", "required": False},
        {"name": "downstream_hint", "type": "string", "description": "Ready-to-paste answer_draft / change_scorecard params sketch for the merged fields.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when branches/fields/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, empty branches, bad caps or unknown op.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the merge (runner-injected).", "required": False},
        {"name": "state_json", "type": "string", "description": "Full capped JSON snapshot registry; pass back via state_json for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "strategy", "type": "string", "label": "Default Strategy", "description": "all_agree|majority|first_success|by_label|prefer|union.", "required": False, "default": "all_agree"},
        {"name": "max_branches", "type": "integer", "label": "Max Branches", "description": "Maximum branches consumed (1-20).", "required": False, "default": 8},
        {"name": "max_fields", "type": "integer", "label": "Max Fields", "description": "Maximum fields reconciled (1-40).", "required": False, "default": 16},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per reason/path/hint char cap (1-500).", "required": False, "default": 200},
    ],
}
```

## Handler plan (`handler.py`)

- Class `BranchMergeHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`/`collections`. No cross-app imports, no core edits, no
  file/shell/network I/O, no execution — it only reasons over supplied branch
  results and emits params.
- **State:** named snapshots live in this app's own tab via `_update_tabs`
  (tab-authoritative — no new module global, no #115 instance); `state_json` is
  an explicit seed/transplant for self-tab read-back (the `replan` pattern).
  `op=clear` resets. Harness keys trusted; caps/strategy via `ctx.get_app_config`
  (`_app_config_from`) with in-action fallback.
- **Decode & select (deterministic):** `branches_json` / `fields_json` /
  `snapshot` / `state_json` accept a JSON string or an already-decoded
  list/dict. A branch is successful when its `status` is in `success_statuses`
  (case-insensitive) or absent; failed branches go to `failed_labels` and are
  excluded from value gathering. Each `result` may be a dict, a JSON string or
  a `{field: value}` map; `source_path` (dotted) is resolved when supplied.
  All loops bounded by `max_branches`/`max_fields`.
- **Gather values:** for each field (explicit rules, else the union of
  top-level keys across successful branches, ordered by first appearance),
  collect `{label, value}` from every successful branch that has the field.
  Canonicalize values for comparison with a JSON-normalized key (dict key order
  insensitive; whitespace/type-coercion-free — `"5"` and `5` remain distinct
  unless a field declares a coercion via `default`-style normalization).
  Missing fields are never treated as a value.
- **Resolve by strategy:** `all_agree` → resolved only if all distinct values
  are equal, else unresolved; `majority` → most common value (stable tie-break
  by first appearance), resolved only if it is a strict majority;
  `first_success` → first successful branch's value; `by_label` → value from
  the branch named in the field's `labels`/`priority` (first present);
  `prefer` → walk the field's `priority` label list and take the first present;
  `union` → concatenate list values (or scalars treated as singletons), dedupe
  canonically, keep first-occurrence order. An explicit `default` resolves an
  otherwise-unresolved field and is recorded as `reason: "default applied"`.
  A `required` field with no resolution and no default goes to `unresolved`
  (never a guessed winner).
- **Handoffs:** `merged_json` = `{"field": chosen_value, ...}` for all resolved
  fields; `card_hint` = ready-to-paste `handoff_card.capture` params for scalar
  merged fields; `bridge_hint` = ready-to-paste `param_bridge.source_json`;
  `downstream_hint` = an `answer_draft` sketch when merged fields look like
  claims/verdicts, else a `change_scorecard` sketch when they look like gate
  flags (heuristic on field names, documented, never a guessed verdict).
  `ready = success_count >= 1 and not unresolved`; an all-agree run emits a
  short confirmation and an empty `conflicts` list.
- **generate_interface:** `interface.build_interface` — header `[branch_merge]
  (label)`, line `Branches: <b>  OK: <s>  Fields: <f>  Conflicts: <c>  Resolved:
  <r>  Ready: <bool>`, capped `<field> <strategy> -> <winner> (<reason>)` conflict
  rows, capped `Unresolved:` / `Next:` lines via `output.truncate_lines` (~50
  lines). Empty hint: `execute with {"branches_json":[{label,status,result}]}`.
- **get_action_summary:** `branch_merge: <op> -> branches=<b> fields=<f> conflicts=<c> ready=<bool>`.
- **Safety:** deterministic, tab-state only, read-only on other tabs, no
  network/file/shell I/O, no execution, no secrets; bounded
  branches/fields/rows/chars; never mutates or runs another app, never
  fabricates a winner for an unresolved conflict. No new shared helper (reuses
  `interface`/`output`).

## Simulator test steps (observe, don't assert)

1. `python main.py -s` → select agent → install/enable `branch_merge`,
   `stage_digest`, `parallel_planner`, `workflow`, `handoff_card`,
   `param_bridge`, `answer_draft`, `change_scorecard`.
2. `{"open_app":"branch_merge","params":{}}` → READ header + "provide
   branches_json" hint.
3. `merge` three branches all reporting `result: {verdict: supported,
   severity: low}` → READ `branch_count=3`, `success_count=3`,
   `conflict_count=0`, `ready=true`, `merged_json` with both values, and a
   short all-agree confirmation.
4. Flip branch C to `verdict: refuted` → READ one `conflicts` row for `verdict`
   listing all three `{label,value}` pairs; with `strategy=majority` → READ
   `resolved=true`, `winner_label` from the two agreeing branches, and
   `merged_json.verdict=supported`.
5. `strategy=all_agree` on the same data → READ `resolved=false`, `verdict` in
   `unresolved`, `ready=false`, never a chosen winner; add a field rule with
   `default="disputed"` → READ `resolved_count=1`, reason "default applied",
   `ready=true`.
6. `by_label` with a field `labels=["reviewer"]` and `prefer` with a
   `priority` list → READ the named/priority branch's value selected. `union`
   on a list-valued field (`tags`) → READ a deduped union in first-occurrence
   order.
7. Set one branch `status="failed"` → READ it in `failed_labels`,
   `success_count=2`, and its value absent from the conflict rows.
8. READ `card_hint`; paste into `handoff_card.capture` → READ accepted. READ
   `bridge_hint`; paste into `param_bridge` → READ accepted params. READ
   `downstream_hint`; paste into `answer_draft` / `change_scorecard` → READ
   accepted params.
9. Edge/error: malformed `branches_json`/`fields_json`, empty branches, bad
   `max_branches`/`max_fields`/`max_chars`, unknown op → each READ a clean
   `success=False`; `max_branches=2`, `max_fields=1`, `max_chars=6` → READ
   `truncated=true`.
10. `set` a named snapshot → READ stored; `run` → READ re-reconciled; `list`
    → READ it; `clear` → READ empty. `{"list_tabs":true}` → confirm a single
    branch_merge tab; `{"close_tab":"<id>"}` → close it.

## Owning dept: **media**

Rationale: it is the missing *join/reconcile* step of the compose loop, beside
`parallel_planner`, `workflow` and `stage_digest` — offline, deterministic,
tab-state, stdlib, no I/O, no execution, no new shared helper, and it emits
params only. Queue rank: **first in the media queue** (ahead of the now-built
`replan` / `criterion_trace` lines) — media owns the fan-out and collect layers,
yet nothing turns parallel branch results into one authoritative value, so the
last writer wins silently and the same disagreement is re-argued every turn
(VISION.md lens #3). It does not overlap `parallel_planner` (pre-run waves),
`stage_digest` (digest only), `data_join` (row-set join), `claim_verdict`
(evidence stances), `branch_gate` (routing), `answer_draft` (prose) or
`change_scorecard` (gate flags). Proposed by ideate 2026-11-18.
