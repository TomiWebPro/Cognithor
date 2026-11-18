# Proposal: `value_provenance` (media)

Status: accepted by gate (2026-11-18) — built by dept/media (commit d69b6de, "dept/media: add value_provenance app"; queue-sync commit ec3bb6c) and merged to main by gate (2026-11-18, merge c8bec46, "gate: merge build/media (value_provenance app, check PASS)") — no conflict. Live in `apps/value_provenance/`, checked off in `BATCH-QUEUE.md` and listed in README (129 apps, table regenerated from live manifests). media-check #7287 per-app CHECK PASS (check_passed=1; canonical simulator clean, branch owned-only); gate's post-merge `python3 tests/sim_observe.py` (exit 0, 54/54 sim manifest checks OK, 129-app discovery catalog incl. `value_provenance`; full session start / catalog / open→execute→close / write→read roundtrip / terminal echo / garbage feedback all observed, OBSERVE SESSION COMPLETE) is the final proof. Builder's standalone open→execute→READ harness observed: record of chain `answer.total ← s3.x ← s2.y ← s1.raw` + trace → success=True traced_count=1 origin_count=1 flag_counts={unbound:1,stale:0,untrusted:0,unverified:1,cycle:0} trustworthy=false with capped tab-readable lineage map and all six handoff hints; `status=fallback` → untrusted=1, stale probe threshold-driven, `checked=true` → unverified=0, self-referential edge → cycle=1 without hang, clean errors on bad JSON/op/as_of, caps truncated=True, state_json seed parity, list/clear + single-tab close. See `proposals/README.md`.

## Purpose (the weakness)

Composed runs move values from step to step through `handoff_card` cards,
`param_bridge` mappings, `{{label.field}}` tokens and `workflow` fan-out — but
nothing records **where a final value came from**. The compose stack can make a
plan correct, validate its shapes, move its data and score its outcome, yet a
result field's lineage is invisible:

1. **No taint signal on the delivered value.** A number in the final answer may
   have originated from a literal the agent typed, a step that failed, a source
   later found stale, or a claim whose `claim_verdict` was `refuted`. `step_check`
   judges one step's shape, `contract_ledger` records key shapes and
   `param_bridge` coerces types; none carries "this value came from *there*"
   forward, so a tainted value ships with the same confidence as a verified one.
2. **Provenance is re-derived by eye every turn.** `run_log` traces *steps* and
   `criterion_trace` maps criteria→evidence; to answer "which step produced this
   field, and was it trusted?" an agent re-walks the handoff cards and params on
   every context rebuild (VISION.md lens #3), and a human stepping into the
   simulator sees no lineage view.
3. **Failures do not propagate.** When a later step consumes a value from an
   earlier step that was retried, skipped or fell back, there is no flag saying
   so; `failure_recovery` records the decision but `plan_readiness`/`step_check`
   validate the value as if nothing happened.
4. **Closeout cannot audit trust.** `run_report` emits an outcome verdict and
   residual gaps but has no value-level trust input, so "we got a result" and
   "the result's inputs were trustworthy" are conflated.

`value_provenance` is a deterministic, offline **tab-state value lineage/taint
tracker** for composed runs. Ops: `record` (add capped edges
`{field, step?, app_id?, value?, source_step?, source_field?, source_app?,
status?, as_of?}` — straight from handoff_card / param_bridge / step_check /
run_log shapes), `trace` (follow source_step/source_field links from a set of
`target_fields`, classify each origin and propagate taint), `list`, `clear`. It
emits a compact lineage map, origin chains, counts, a `trustworthy` flag and
ready-to-paste handoffs: `plan_dryrun` / `step_check` (re-verify), `param_bridge`
(re-map), `answer_review` / `grounding_check` (net — re-ground tainted answer
fields), `run_report` (record trust as a cost/quality signal) and
`assumption_ledger` (mem — open an assumption for unverifiable origins). Stdlib
`json`/`re`/`collections`, offline, tab-state, no filesystem/network/shell I/O,
no execution — values are data only. No new shared helper (reuses
`apps/_lib/interface`, `apps/_lib/output`).

Distinct from `param_bridge` (maps a value's shape/type, no lineage),
`handoff_card` (stores named values, no origin/taint), `contract_ledger`
(schema shapes, not value history), `run_log` (step trace, not field lineage),
`criterion_trace` (criterion→evidence, not value→origin), `grounding_check`
(quote→source for research text), `source_load_map` (claim→source, net) and
`branch_merge` (resolves conflicting branch values, no provenance audit). Emits
params only.

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "value_provenance",
    "name": "Value Provenance",
    "description": (
        "Deterministic offline value-lineage and taint tracker for composed runs: "
        "record where each handed-off field came from, follow source_step links "
        "from a target field to its origins, flag unbound / stale / untrusted / "
        "unverified values, and emit a compact lineage map plus ready-to-paste "
        "plan_dryrun / step_check / param_bridge / answer_review / run_report / "
        "assumption_ledger handoffs. Stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧬",
    "parameters": [
        {"name": "op", "type": "string", "description": "record|trace|list|clear (default trace).", "required": False, "default": "trace", "enum": ["record", "trace", "list", "clear"]},
        {"name": "name", "type": "string", "description": "Named lineage graph (default 'default').", "required": False, "default": "default"},
        {"name": "edges_json", "type": "string", "description": "JSON list of {field,step?,app_id?,value?,source_step?,source_field?,source_app?,status?,as_of?} edges; JSON string accepted.", "required": False, "default": "[]"},
        {"name": "target_fields", "type": "string", "description": "Comma-separated field names to trace (empty = all leaf fields).", "required": False, "default": ""},
        {"name": "as_of", "type": "string", "description": "Reference ISO date/time for staleness; edges with an older as_of are stale.", "required": False, "default": ""},
        {"name": "stale_after_seconds", "type": "integer", "description": "Age threshold for a dated origin to be stale (0 = off; 1-8640000, default 0).", "required": False, "default": 0},
        {"name": "untrusted_statuses", "type": "string", "description": "Comma-separated origin statuses treated as untrusted (default refuted,uncertain,failed,fallback,skipped).", "required": False, "default": "refuted,uncertain,failed,fallback,skipped"},
        {"name": "require_check", "type": "boolean", "description": "When true, an origin with no step_check pass record is flagged unverified.", "required": False, "default": True},
        {"name": "max_edges", "type": "integer", "description": "Max edges retained (1-200, default 80).", "required": False, "default": 80},
        {"name": "max_depth", "type": "integer", "description": "Max lineage hops traced (1-12, default 6).", "required": False, "default": 6},
        {"name": "max_chars", "type": "integer", "description": "Per value/reason/hint char cap (1-500, default 200).", "required": False, "default": 200},
        {"name": "agent_id", "type": "string", "description": "State owner (trusted harness id injected by the runner).", "required": False, "default": ""},
        {"name": "state_json", "type": "string", "description": "Capped JSON seed/transplant of the lineage registry; wins over tab state when supplied.", "required": False},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op ran (tainted values are a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "name", "type": "string", "description": "Lineage graph used/affected.", "required": False},
        {"name": "edge_count", "type": "integer", "description": "Edges in the graph after the op.", "required": False},
        {"name": "traced_count", "type": "integer", "description": "Target fields traced.", "required": False},
        {"name": "origin_count", "type": "integer", "description": "Distinct origins reached across all traces.", "required": False},
        {"name": "flag_counts", "type": "object", "description": "Counts by fixed flag {unbound,stale,untrusted,unverified,cycle} (zeros included).", "required": False},
        {"name": "trustworthy", "type": "boolean", "description": "True when no traced field carries any flag and no cycle was found.", "required": False},
        {"name": "fields", "type": "list", "description": "Capped [{field,chain,origin,flags,status,as_of,reason}] rows, flagged fields first.", "required": False},
        {"name": "tainted", "type": "list", "description": "Capped [{field,flags,reason}] rows for flagged target fields.", "required": False},
        {"name": "cycles", "type": "list", "description": "Capped field chains that loop back on themselves.", "required": False},
        {"name": "report", "type": "string", "description": "Compact tab-readable lineage map with per-field flags.", "required": False},
        {"name": "dryrun_hint", "type": "string", "description": "Ready-to-paste plan_dryrun params to re-rehearse a tainted chain.", "required": False},
        {"name": "check_hint", "type": "string", "description": "Ready-to-paste step_check params for unverified origins.", "required": False},
        {"name": "remap_hint", "type": "string", "description": "Ready-to-paste param_bridge params to re-map from a trusted origin.", "required": False},
        {"name": "ground_hint", "type": "string", "description": "Ready-to-paste answer_review / grounding_check params for tainted answer fields.", "required": False},
        {"name": "report_hint", "type": "string", "description": "Ready-to-paste run_report params recording trust as a quality signal.", "required": False},
        {"name": "assumption_hint", "type": "string", "description": "Ready-to-paste assumption_ledger.declare params for unverifiable origins.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when edges/chains/fields/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, bad caps/flags/as_of, or unknown op.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent owning the graph (runner-injected).", "required": False},
        {"name": "state_json", "type": "string", "description": "Full capped lineage registry; pass back via state_json for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "stale_after_seconds", "type": "integer", "label": "Stale After Seconds", "description": "Age threshold for a dated origin to be stale (0 = off).", "required": False, "default": 0},
        {"name": "untrusted_statuses", "type": "string", "label": "Untrusted Statuses", "description": "Comma-separated origin statuses treated as untrusted.", "required": False, "default": "refuted,uncertain,failed,fallback,skipped"},
        {"name": "max_edges", "type": "integer", "label": "Max Edges", "description": "Maximum edges retained (1-200).", "required": False, "default": 80},
        {"name": "max_depth", "type": "integer", "label": "Max Depth", "description": "Maximum lineage hops traced (1-12).", "required": False, "default": 6},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per value/reason/hint char cap (1-500).", "required": False, "default": 200},
    ],
}
```

## Handler plan (`handler.py`)

- Class `ValueProvenanceHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`/`collections`. No cross-app imports, no core edits, no
  filesystem/shell/network I/O, no execution — values are data only. It only
  reasons over supplied edges and emits params.
- **State:** named lineage graphs + last trace live in this app's own tab via
  `_update_tabs` (tab-authoritative — no module global, no #115 instance, same
  pattern as `plan_readiness`/`step_memo`); `state_json` is an explicit
  seed/transplant for self-tab read-back. `edges_json` supplies an inline graph
  for a stateless `trace` path; `list` re-reads via the injected context,
  `clear` resets. Harness keys trusted; caps/flags via `ctx.get_app_config`
  (`_app_config_from`) with in-action fallback.
- **Decode (deterministic):** `edges_json` accepts a JSON string or decoded
  list; a wrapped handoff_card / param_bridge / step_check / run_log result is
  also accepted and scraped for `field`/`step`/`value`/`source_step`/
  `source_field`/`status`/`as_of`. Text is control-char-scrubbed and char-capped;
  an edge with no `field` is skipped to an `unresolved` note. Edges dedupe on
  `(field, source_step, source_field)` idempotently.
- **Trace (fixed):** for each target field (or all leaf fields when none given),
  follow `source_step`/`source_field` links up to `max_depth`, building an
  ordered chain; an origin is a node with no further `source_step`, or a node
  whose `value` was supplied. Classify flags, each with a fixed reason:
  `unbound` = a literal `value` with no `source_step` (origin is an agent-typed
  constant); `stale` = origin `as_of` older than `as_of` minus
  `stale_after_seconds` (when both a reference and a threshold are given);
  `untrusted` = origin `status` in `untrusted_statuses`;
  `unverified` = `require_check` and no edge in the chain carries a
  `step_check` pass record (a `checked=true`/`passed=true` marker on an edge is
  the only accepted evidence); `cycle` = a field reappears in its own chain
  (truncated, never looped). Absence of a record is never treated as a pass.
- **Scoring:** `flag_counts` always includes all five keys (zeros included).
  `trustworthy = (no flags on any traced field and no cycles)`. Rows are sorted
  flagged-first, then by field name; `tainted` lists only flagged target fields.
  No model output or timing enters the classification.
- **Handoffs:** `dryrun_hint` re-rehearses a tainted chain with `plan_dryrun`;
  `check_hint` asks `step_check` to verify unverified origins; `remap_hint`
  re-maps from a trusted origin via `param_bridge`; `ground_hint` sends tainted
  answer fields to `answer_review`/`grounding_check`; `report_hint` records
  trust in `run_report`; `assumption_hint` opens an `assumption_ledger` entry
  for an unverifiable origin. All are ready-to-paste param payloads — never an
  executed step and never a rewrite of the value.
- **generate_interface:** `interface.build_interface` — header
  `[value_provenance] (label)`, line
  `Fields: <f>  Origins: <o>  Tainted: <t>  Trustworthy: <bool>  Flags: U/S/T/V/C=<u>/<s>/<t>/<v>/<c>`,
  capped `<field> <- <origin> [flags] <reason>` rows (flagged first) and capped
  `Next:` lines via `output.truncate_lines` (~50 lines). Empty hint:
  `execute with {"op":"record","edges_json":[{field:"answer.x",step:"s3",
  source_step:"s2",source_field:"y"},...]}`.
- **get_action_summary:**
  `value_provenance: <op> -> fields=<f> tainted=<t> trustworthy=<bool>`.
- **Safety:** deterministic, tab-state only, read-only on other tabs, stdlib,
  no network/file/shell I/O, no execution, no secrets; bounded edges/depth/fields
  /chars; never mutates or runs another app, never asserts a value is correct.
  No new shared helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)

1. `python main.py -s` → select agent → install/enable `value_provenance`,
   `handoff_card`, `param_bridge`, `step_check`, `plan_dryrun`, `run_log`,
   `run_report`, `answer_review`, `grounding_check`, `assumption_ledger`.
2. `{"open_app":"value_provenance","params":{}}` → READ header + "record edges"
   hint.
3. `record` a chain `answer.total <- s3.x <- s2.y <- s1.raw` where `s1.raw` has
   `value=42` and no `source_step` → `trace` target `answer.total` → READ a
   3-hop chain, `origin_count=1`, an `unbound` flag on `s1.raw`, `trustworthy=false`,
   and non-empty `remap_hint` / `assumption_hint`; paste `assumption_hint` into
   `assumption_ledger.declare` → READ accepted.
4. Mark `s2` with `status=fallback` and re-`trace` → READ an additional
   `untrusted` flag on `s2.y` with its reason; READ `flag_counts.untrusted>=1`.
5. Give `s1.raw` an old `as_of` and call `trace` with a later `as_of` and
   `stale_after_seconds>0` → READ a `stale` flag; with `stale_after_seconds=0`
   → READ the stale flag gone (threshold off), proving the flag is explicit.
6. With `require_check=true` and no `checked` marker → READ `unverified` on the
   chain and a non-empty `check_hint`; add `checked=true` to `s1.raw` → re-trace
   → READ `unverified` gone; paste `check_hint` into `step_check` → READ accepted.
7. Record a self-referential edge (`s2.y` sourced from itself) → `trace` → READ
   a `cycle` row, the chain truncated at `max_depth`, and `trustworthy=false`
   (never a hang).
8. Edge/error: malformed `edges_json`, a bad `as_of`/`stale_after_seconds`/caps,
   unknown op → each READ a clean `success=False`; long values + `max_edges=1`,
   `max_chars=6`, `max_depth=1` → READ `truncated=true`.
9. Seed via `state_json` and `trace` → READ the same flags as the tab-backed path
   (offline parity); `list` → READ the graph re-read from the tab; `clear` → READ
   empty; `{"list_tabs":true}` → confirm a single value_provenance tab;
   `{"close_tab":"<id>"}` → close it.

## Owning dept: **media**

Rationale: it is the missing *value-level trust* layer of the compose loop, beside
the plan/data/execute/observe/recover/score apps media already owns — per-agent
tab-state, deterministic, stdlib, no I/O, no execution, no new shared helper,
emits params only. Queue rank: **first among the genuinely unbuilt media
entries** (the six stale already-built duplicate lines in this queue are skipped
by builders); media's compose stack can validate and score a run but cannot say
where a delivered field came from or whether its inputs were trusted, so a
human in the simulator cannot audit a result's lineage. It does not overlap
`param_bridge` (shape mapping), `handoff_card` (value storage), `contract_ledger`
(schema shapes), `run_log` (step trace), `criterion_trace` (criterion→evidence),
`grounding_check` (quote→source), `source_load_map` (claim→source) or
`branch_merge` (branch-value reconciliation). Proposed by ideate 2026-11-18.
