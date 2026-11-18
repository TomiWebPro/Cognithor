# Proposal: `metric_recompute` (net)

Status: accepted by gate (2026-11-18) — built by dept/net (commits ba9df04 + 9c236b7) and merged to main by gate (2026-11-18, merges ffe568f + a3264db); live in `apps/metric_recompute/`, checked off in `BATCH-QUEUE.md` and listed in README (114 apps). Gate's post-merge `tests/sim_observe.py` (exit 0, all manifests OK, catalog includes metric_recompute; session start, catalog, open/execute/close, write->read, terminal and garbage feedback all observed) is the final proof. See `proposals/README.md`.

## Purpose (the weakness)

The research loop can find, rank, quote and adjudicate evidence, but the final
numeric claim is still **trusted on provenance** rather than re-derived:

1. **Numbers in answers are never recomputed.** `metric_reconcile` groups
   numeric observations it is *given* and picks a current value / flags
   conflicts — it never recomputes a statistic from the underlying rows. A
   claim like "the failure rate is 12%" ships if one trusted source says so,
   even when the source CSV says 4%.
2. **The raw rows are already in the harness.** `csv_table`, `sqlite_query`,
   `data_join` and `data_profile` all produce capped `{column:value}` row-sets;
   `data_profile` even reports per-column ranges/cardinality. But nothing closes
   the loop "recompute statistic X from these rows → compare to the claimed
   value → verdict", so the agent either hand-computes in its head (error-prone,
   re-done every turn — VISION.md lens #3) or defers to authority.
3. **Quote grounding does not cover numbers.** `grounding_check` verifies
   quote↔source text matches; `provenance_check` follows origin links; neither
   checks that a numeric value follows from the data it cites. A perfectly
   grounded quote can still carry an arithmetic or denominator error.
4. **Discrepancies have no handoff.** When a number is wrong, the agent must
   redo the reconciliation and citation bookkeeping by hand each turn instead
   of handing a ready-to-paste correction to `claim_verdict` / `answer_review`.

`metric_recompute` is a deterministic, offline **numeric-claim verifier**. Given
a capped `rows_json` row-set (the `csv_table` / `sqlite_query` / `data_join` /
`data_profile` shape) and a capped `claims_json` list of numeric claims
`{id, text?, metric, column?, filter?, check, value, tolerance?, relative_tol?, source?}`,
it recomputes each statistic from the rows (`count`, `sum`, `mean`, `median`,
`min`, `max`, `unique_count`, `rate`), compares it to the claimed value under an
explicit tolerance and a `check` operator (`eq` / `gte` / `lte`), and emits a
per-claim `confirmed` / `refuted` / `indeterminate` verdict with the computed
value, delta and reason. `op=verify` scores supplied data, `op=set` stores a
dataset + claims in tab state, `op=run` re-scores stored data, `list`/`clear`
manage it. Handoffs feed the **existing** apps: a `metric_reconcile`
observations map, a `claim_verdict` evidence sketch (support/contradict by
verdict), an `answer_review` hint naming refuted numeric claims, and a
`fetch_url`/`web_search` hint when rows are missing/stale.

Stdlib `json`/`re`/`statistics`/`math`, tab-state, no network/file/shell I/O, no
execution — it only recomputes over supplied rows and emits params.
Distinct from `metric_reconcile` (reconciles given values, no recomputation),
`data_profile` (profiles column shapes, no claimed-value comparison),
`grounding_check` (text/quote fidelity, not arithmetic), `python_sandbox`
(executes agent-authored code, no claim vocabulary) and `claim_verdict`
(weighs evidence stances, never recomputes a number).

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "metric_recompute",
    "name": "Metric Recompute",
    "description": (
        "Deterministic offline numeric-claim verifier for the research loop: "
        "recompute capped statistics (count/sum/mean/median/min/max/unique_count/"
        "rate) from a supplied row-set, compare each to a claimed value under an "
        "explicit tolerance and eq/gte/lte check, emit confirmed/refuted/"
        "indeterminate verdicts with computed values and deltas, and hand "
        "corrections to metric_reconcile / claim_verdict / answer_review. Stdlib, "
        "tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧮",
    "parameters": [
        {"name": "op", "type": "string", "description": "verify|set|run|list|clear (default verify). verify scores supplied rows/claims; set stores a dataset+claims; run re-scores stored data.", "required": False, "default": "verify", "enum": ["verify", "set", "run", "list", "clear"]},
        {"name": "rows_json", "type": "string", "description": "JSON list of row objects {column:value} (csv_table/sqlite_query/data_join/data_profile shape).", "required": False, "default": "[]"},
        {"name": "claims_json", "type": "string", "description": "JSON list of claims {id,text?,metric,column?,filter?,check,value,tolerance?,relative_tol?,source?}. metric=count|sum|mean|median|min|max|unique_count|rate; check=eq|gte|lte (default eq).", "required": False, "default": "[]"},
        {"name": "dataset", "type": "string", "description": "For set: JSON {rows:[...], claims:[...]} stored in tab state. A JSON string is also accepted.", "required": False},
        {"name": "name", "type": "string", "description": "Dataset name for set/run/list/clear (empty = current).", "required": False, "default": ""},
        {"name": "state_json", "type": "string", "description": "Capped JSON seed/transplant of the dataset registry {datasets,current}; wins over tab state when supplied.", "required": False},
        {"name": "tolerance", "type": "string", "description": "Default absolute tolerance when a claim omits it (0-1e9, default 0); value==0 uses 1e-9.", "required": False, "default": "0"},
        {"name": "max_rows", "type": "integer", "description": "Max rows consumed (1-200, default 60).", "required": False, "default": 60},
        {"name": "max_claims", "type": "integer", "description": "Max claims consumed (1-40, default 20).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per text/reason/hint char cap (1-500, default 200).", "required": False, "default": 200},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op ran (a refuted/indeterminate finding is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "dataset_name", "type": "string", "description": "Dataset scored (or empty for inline verify).", "required": False},
        {"name": "row_count", "type": "integer", "description": "Rows consumed.", "required": False},
        {"name": "claim_count", "type": "integer", "description": "Claims evaluated.", "required": False},
        {"name": "confirmed", "type": "integer", "description": "Claims whose claimed value matched the recomputed value.", "required": False},
        {"name": "refuted", "type": "integer", "description": "Claims whose claimed value contradicted the recomputed value.", "required": False},
        {"name": "indeterminate", "type": "integer", "description": "Claims that could not be recomputed (missing column/non-numeric/empty filter).", "required": False},
        {"name": "clean", "type": "boolean", "description": "True when every claim was confirmed.", "required": True},
        {"name": "rows", "type": "list", "description": "Capped [{id,text,metric,computed,claimed,delta,check,verdict,reason,source}] rows, one per claim.", "required": False},
        {"name": "discrepancy_ids", "type": "list", "description": "Capped ids of refuted claims.", "required": False},
        {"name": "indeterminate_ids", "type": "list", "description": "Capped ids of claims that could not be recomputed.", "required": False},
        {"name": "reconcile_json", "type": "string", "description": "Ready-to-paste metric_reconcile observations_json of {id: computed} values.", "required": False},
        {"name": "verdict_json", "type": "string", "description": "Ready-to-paste claim_verdict evidence rows: supports for confirmed, contradicts for refuted, neutral for indeterminate.", "required": False},
        {"name": "review_hint", "type": "string", "description": "Ready-to-paste answer_review params flagging refuted numeric claims in the current draft.", "required": False},
        {"name": "search_hint", "type": "string", "description": "Ready-to-paste fetch_url / web_search params to re-source rows for indeterminate claims.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when rows/claims/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, empty rows/claims, bad metric/check/tolerance/caps or unknown op.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the verifier (runner-injected).", "required": False},
        {"name": "state_json", "type": "string", "description": "Full capped JSON dataset registry; pass back via state_json for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "tolerance", "type": "string", "label": "Default Tolerance", "description": "Default absolute tolerance when a claim omits one (0-1e9).", "required": False, "default": "0"},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Maximum rows consumed (1-200).", "required": False, "default": 60},
        {"name": "max_claims", "type": "integer", "label": "Max Claims", "description": "Maximum claims consumed (1-40).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per text/reason/hint char cap (1-500).", "required": False, "default": 200},
    ],
}
```

## Handler plan (`handler.py`)

- Class `MetricRecomputeHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`/`statistics`/`math`. No cross-app imports, no core edits,
  no file/shell/network I/O, no execution — it only recomputes over supplied
  rows and emits params.
- **State:** stored datasets live in this app's own tab via `_update_tabs`
  (tab-authoritative — no new module global, no #115 instance); `state_json` is
  an explicit seed/transplant for self-tab read-back (claim_cluster pattern).
  `op=clear` resets. Harness keys trusted; caps via `ctx.get_app_config`
  (`_app_config_from`) with in-action fallback.
- **Parsing (deterministic):** `rows_json`/`claims_json`/`dataset`/`state_json`
  accept a JSON string or an already-decoded list/dict. Row values are coerced
  to float when a numeric metric needs them; a non-numeric value makes that
  claim `indeterminate` with a fixed reason (never a guessed 0). A claim's
  optional `filter` is `{column, op, value}` with op `eq|ne|gt|gte|lt|lte|
  contains`; filters apply before aggregation. `rate` counts rows whose
  `column` is truthy/non-zero over the filtered rows (empty denominator →
  indeterminate). All loops are bounded by `max_rows`/`max_claims`.
- **Recompute & compare:** `count` (filtered rows), `sum`/`mean`/`median`/
  `min`/`max` (numeric `column`), `unique_count` (distinct coerced values of
  `column`). Comparison uses `tol = max(absolute tolerance, relative_tol *
  abs(value))` (with `1e-9` when value==0 and no tolerance). `check=eq`:
  `confirmed` iff `abs(computed - value) <= tol`; `gte`: iff `computed >=
  value - tol`; `lte`: iff `computed <= value + tol`; otherwise `refuted`.
  `delta = round(computed - value, 6)`. `clean = (refuted == 0 and
  indeterminate == 0 and claim_count > 0)`.
- **Handoffs:** `reconcile_json` = `{"observations":{id: computed,...}}`;
  `verdict_json` = `claim_verdict` evidence rows keyed by claim id with stance
  `supports`/`contradicts`/`neutral` and confidence 1.0 (computed) or 0.0;
  `review_hint` names refuted claim ids for `answer_review`; `search_hint` is a
  `fetch_url`/`web_search` sketch for the source of an indeterminate claim. A
  clean run emits no correction handoff and a short "all numeric claims
  recompute" confirmation.
- **generate_interface:** `interface.build_interface` — header
  `[metric_recompute] (label)`, line `Rows: <n>  Claims: <c>  OK: <ok>  Refuted: <r>  ?: <i>  Clean: <bool>`,
  capped `<id> <metric> = <computed> (claimed <value>, delta <d>) <verdict> — <reason>`
  rows, capped `Next:` line via `output.truncate_lines` (~50 lines). Empty hint:
  `execute with {"rows_json":[{...}],"claims_json":[{...}]}`.
- **get_action_summary:** `metric_recompute: <op> -> claims=<c> ok=<ok> refuted=<r> clean=<bool>`.
- **Safety:** deterministic, tab-state only, read-only on other tabs, no
  network/file/shell I/O, no execution, no secrets; bounded
  rows/claims/rows/chars; never mutates or runs another app. No new shared
  helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)

1. `python main.py -s` → select agent → install/enable `metric_recompute`,
   `metric_reconcile`, `claim_verdict`, `answer_review`, `csv_table`.
2. `{"open_app":"metric_recompute","params":{}}` → READ header + "provide
   rows_json and claims_json" hint.
3. `verify` rows `[{"ok":1,"v":2},{"ok":0,"v":8},{"ok":1,"v":4}]` with claims
   `count=3` (confirmed), `mean(v)=14/3` (refuted if claimed 5), `sum(v)=14`
   (confirmed) → READ `row_count=3`, `claim_count=3`, `confirmed=2`,
   `refuted=1`, `indeterminate=0`, `clean=false`, per-claim computed values,
   deltas and reasons, `discrepancy_ids` naming the mean claim.
4. READ `reconcile_json`; paste into `metric_reconcile` → READ accepted
   observations. READ `verdict_json`; paste into `claim_verdict` → READ one
   supports row and one contradicts row. READ `review_hint`; paste into
   `answer_review` → READ the refuted numeric claim flagged.
5. `rate` claim (`column=ok`, claimed `0.6` for 2/3) with `tolerance="0.4"` →
   READ `confirmed` (within tol); same claim `tolerance="0"` → READ `refuted`.
6. `check="gte"` with claimed lower bound below computed → READ `confirmed`;
   claimed lower bound above computed → READ `refuted`; `check="lte"` likewise.
   `relative_tol="0.1"` on a large value → READ a wider acceptance band.
7. Filter path: claim with `filter={"column":"ok","op":"eq","value":1}` →
   READ `count=2`, `mean=3` over the filtered rows only.
8. Indeterminate path: claim on a missing column, a non-numeric value and an
   empty filter → READ `indeterminate` with fixed reasons, never a guessed
   number; READ `search_hint` and paste into `web_search` → READ accepted params.
9. Edge/error: malformed `rows_json`/`claims_json`, empty rows, bad
   `metric`/`check`/`tolerance`, unknown op → each READ a clean `success=False`;
   `max_rows=2`, `max_claims=1`, `max_chars=6` → READ `truncated=true`.
10. `set` a named dataset + claims → READ stored; `run` → READ re-scored
    result; `list` → READ it; `clear` → READ empty. `{"list_tabs":true}` →
    confirm a single metric-recompute tab; `{"close_tab":"<id>"}` → close it.

## Owning dept: **net**

Rationale: it is the missing *verify-from-raw-data* step of the research loop,
beside `metric_reconcile`, `grounding_check` and `answer_review` — offline,
deterministic, tab-state, stdlib, no I/O, no execution, no new shared helper,
and it emits params only. Queue rank: **first in the net queue** (ahead of the now-built
`source_dedup` / `counterevidence_plan` / `query_reformer` lines) —
those refine the *search* front, but a numeric claim that is never recomputed
can ship as fact even when the cited rows disagree, so this cheap verifier
closes a correctness hole in every research answer. It does not overlap
`metric_reconcile` (given values), `data_profile` (column shapes),
`grounding_check` (quote fidelity), `python_sandbox` (free-form code) or
`claim_verdict` (evidence stances). Proposed by ideate 2026-11-18.
