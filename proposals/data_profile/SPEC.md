# Proposal: `data_profile` (media)

Status: accepted by gate (2026-11-18) — built by dept/media (commit e0fb6c8, run 72) and merged to main by gate (2026-11-18, merge 97075ba); live in `apps/data_profile/`, checked off in `BATCH-QUEUE.md` and listed in README. media-check #6735 saw a NO-OP (branch already merged by gate); the gate's post-merge `tests/sim_observe.py` (exit 0, all manifests OK, 87 catalog apps) is the final proof. See `proposals/README.md`.

## Purpose (the weakness)
"Composing existing apps" is where agents are weakest, and the compose stack
has a blind spot **between producing row-sets and joining them**:

1. **Nobody inspects the contents of a row-set.** `csv_table` previews/filters a
   file, `field_extract` emits `{field:value}` rows, `sqlite_query` returns
   rows, and `data_join` merges them. `contract_ledger` records key *shapes*
   across apps and `step_check` checks a *single step result* against required
   keys/types. None profiles the actual column values: a join key that is 60%
   empty, a column with mixed `int`/`str` values, or a duplicate key passes
   every gate and fails at step 4 — leaving the partial staged tabs this whole
   stack exists to prevent.
2. **Joining on a bad key is a silent data-loss bug.** `data_join` needs an
   `on` key; the agent guesses it from column names. If the guessed key is
   mostly empty or non-unique, an inner join quietly drops most rows and the
   agent reports a complete result from a truncated one.
3. **No ready-to-paste clean hand-off.** Even after noticing dirty rows, the
   agent retypes the `data_join.load` params every turn (VISION.md lens #3,
   waste).

`data_profile` is a deterministic, read-only **row-set data-quality gate** for
composed runs: from a capped `rows_json` list of flat `{column:value}` rows (the
shape `csv_table`/`sqlite_query`/`data_join` emit), infer per-column types,
empties, cardinality and numeric ranges, check a nominated join key, emit capped
`columns` and `issues` rows with severities, a `clean` flag, a `suggested_key`,
a cleaned row-set and ready-to-paste `data_join` params. Stdlib `json`/`re`/
`math`, tab-state, no I/O, fully human-observable in the simulator. Distinct
from `csv_table` (file preview/filter), `data_join` (merging), `field_extract`
(text→rows), `contract_ledger` (cross-app key shapes) and `step_check` (one
result's contract). No new shared helper.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "data_profile",
    "name": "Data Profile",
    "description": (
        "Deterministic read-only data-quality profiler for composed runs: infer "
        "column types/empties/cardinality/ranges over a capped row-set, check a "
        "join key, emit capped issues with severities, a clean flag, a suggested "
        "key, cleaned rows and ready-to-paste data_join params. Stdlib, "
        "tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🔬",
    "parameters": [
        {"name": "op", "type": "string", "description": "load|profile|list|clear (default profile). profile uses rows_json when supplied, else a loaded set.", "required": False, "default": "profile", "enum": ["load", "profile", "list", "clear"]},
        {"name": "name", "type": "string", "description": "Row-set name for op=load / included in the hand-off params.", "required": False, "default": ""},
        {"name": "rows_json", "type": "string", "description": "JSON list of flat {column:value} rows to profile (primary offline path).", "required": False, "default": "[]"},
        {"name": "rows_state", "type": "string", "description": "Capped JSON seed/transplant of the named row-set registry; wins over tab state when supplied.", "required": False},
        {"name": "key", "type": "string", "description": "Column to treat as the intended join key (empty = only suggest).", "required": False, "default": ""},
        {"name": "max_empty_pct", "type": "integer", "description": "Empty percentage at/above which a column is flagged high_null (0-100, default 20).", "required": False, "default": 20},
        {"name": "max_rows", "type": "integer", "description": "Max input/cleaned rows profiled (1-200, default 100).", "required": False, "default": 100},
        {"name": "max_cols", "type": "integer", "description": "Max columns profiled (1-40, default 20).", "required": False, "default": 20},
        {"name": "max_values", "type": "integer", "description": "Max distinct/sample values counted per column (1-100, default 30).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "description": "Per value/sample/detail char cap (1-1000, default 200).", "required": False, "default": 200},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a row-set was parsed and profiled (dirty data is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "name", "type": "string", "description": "Row-set name as resolved.", "required": False},
        {"name": "row_count", "type": "integer", "description": "Rows profiled (before the return cap).", "required": False},
        {"name": "column_count", "type": "integer", "description": "Columns profiled.", "required": False},
        {"name": "columns", "type": "list", "description": "Capped [{name, type, filled, empty_pct, distinct, min, max, sample}] rows.", "required": False},
        {"name": "issues", "type": "list", "description": "Capped [{severity, code, column, detail}] rows; code in empty_key|duplicate_key|mixed_type|high_null|all_empty.", "required": False},
        {"name": "issue_count", "type": "integer", "description": "Issues retained.", "required": False},
        {"name": "clean", "type": "boolean", "description": "True when no error-severity issue was found.", "required": False},
        {"name": "key_stats", "type": "dict", "description": "For the nominated key: {key, present, unique, duplicate_rows, empty}.", "required": False},
        {"name": "suggested_key", "type": "string", "description": "Column with the best present-ratio x uniqueness score (empty when none).", "required": False},
        {"name": "clean_rows", "type": "list", "description": "Capped rows with empty-key rows removed when a key was given (else the input rows).", "required": False},
        {"name": "load_params", "type": "dict", "description": "Ready-to-paste data_join params {op:'load', name:<name>, rows:<clean_rows>}.", "required": False},
        {"name": "sets", "type": "list", "description": "Capped [{name, rows, columns}] rows for op=list.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when rows/columns/values/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, non-list/non-object rows or bad caps.", "required": False},
    ],
    "config_schema": [
        {"name": "max_empty_pct", "type": "integer", "label": "Max Empty %", "description": "Empty percentage at/above which a column is flagged (0-100).", "required": False, "default": 20},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Maximum rows profiled (1-200).", "required": False, "default": 100},
        {"name": "max_cols", "type": "integer", "label": "Max Columns", "description": "Maximum columns profiled (1-40).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per value/sample char cap (1-1000).", "required": False, "default": 200},
    ],
}
```

## Handler plan (`handler.py`)
- Class `DataProfileHandler(AppHandler)`; imports only
   `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
   No cross-app imports, no core edits, no file/shell/network I/O, no writes to
   other tabs — it only profiles pasted/held rows and emits a param sketch.
- **State:** named row-sets are echoed into this app's own tab via
   `_update_tabs` (the `data_join` tab-authoritative pattern — no new #115
   global). `rows_state` wins for seed/transplant; `op=clear` resets.
   Harness keys trusted/injected (#107); caps via `ctx.get_app_config` with an
   in-action fallback.
- **Input:** `rows_json` must parse to a list of flat objects with scalar
   values; nested values are stringified and char-capped. Malformed JSON, a
   non-list, a non-object row, an unknown op or a bad cap is a clean
   `success=False` error. `max_empty_pct` is validated to [0,100] with a NaN
   guard. No user-supplied regex is compiled (no ReDoS surface).
- **Profiling:** empty = `None`, `""` or whitespace-only. Per non-empty value,
   classify `integer` → `number` → `boolean` → `string` with strict parsing
   (booleans checked before integers, as in `contract_diff`); a column's `type`
   is the majority type and `mixed_type` is emitted when a second type exceeds
   a small tolerance. Count `filled`, `empty_pct`, capped `distinct`, numeric
   `min`/`max` when all values are numeric, and one char-capped `sample`.
- **Key check:** for the nominated `key`, count `present`/`unique`/
   `duplicate_rows`/`empty`; emit `empty_key` (error) when any key is empty,
   `duplicate_key` (error) on duplicates, `all_empty` (error) when no row has
   the key, and `high_null` (warning) when a column's `empty_pct >=
   max_empty_pct`. `suggested_key` scores each column by
   `present_ratio x unique_ratio` (tie-break by name) — a concrete answer to
   "what should `data_join.on` be?".
- **Hand-off:** `clean_rows` drops empty-key rows when a key was supplied
   (otherwise the capped input rows); `load_params =
   {"op":"load","name":<name>,"rows":<clean_rows>}` for `data_join`. `clean`
   is false only for error-severity issues, so a `high_null` warning keeps the
   gate green while staying visible.
- **generate_interface:** `interface.build_interface` — header
   `[data_profile] (label)`, `Rows: <n>  Cols: <c>  Issues: <i>  Clean:
   <yes/no>  Key: <key|> <suggested>`, capped `<severity> <code> <column> —
   <detail>` rows plus a compact `name | type | empty% | distinct` column list,
   and a `Next: <load_params>` hint via `output.truncate_lines` (~50 lines).
   Empty hint: `execute with {"rows_json":"[{\"id\":\"1\",\"score\":3},{\"id\":\"\",\"score\":7}]","key":"id"}`.
- **get_action_summary:**
   `data_profile: rows=<n> cols=<c> issues=<i> clean=<yes/no> key=<suggested>`.
- **Safety:** deterministic, read-only, stdlib only (`json`/`re`/`math`); no
   I/O, no writes, no execution, no network, no secrets (all values char-capped
   and echoed only into capped rows/sketches). Never mutates a tab other than
   its own. No new shared helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `data_profile`.
2. `{"open_app":"data_profile","params":{}}` → READ header + "Not executed yet"
   hint.
3. `{"name":"users","key":"id","rows_json":"[{\"id\":\"1\",\"score\":3,\"team\":\"a\"},{\"id\":\"2\",\"score\":\"high\",\"team\":\"a\"},{\"id\":\"\",\"score\":9,\"team\":\"b\"},{\"id\":\"2\",\"score\":4,\"team\":\"b\"}]"}` →
   READ `row_count=4`, `column_count=3`, `columns` rows (score `type=mixed`
   with a `mixed_type` issue), `issues` with `empty_key` and `duplicate_key`,
   `clean=false`, `key_stats` (`empty=1`, `duplicate_rows=1`), `suggested_key`,
   `clean_rows` with the empty-key row removed, and `load_params`.
4. Paste `load_params` into `data_join` (`op=load`) → READ the cleaned set
   loaded with the expected row count (hand-off check).
5. Re-profile with `key":"team"` → READ no `empty_key` issue; `clean=true`
   when no error-severity issue remains (a `high_null` warning may stay).
6. `{"max_empty_pct":0}` on a column with any empties → READ a `high_null`
   warning while `clean` stays true (warning, not error).
7. `{"rows_json":"[{\"a\":null},{\"a\":\"  \"}]"}` → READ an `all_empty` issue
   and an empty `suggested_key`.
8. `{"rows_json":"not json"}`, `{"rows_json":"{\"a\":1}"}`,
   `{"rows_json":"[1,2]"}`, `{"max_empty_pct":500}` → READ clean
   `success=False` errors with the registry unchanged.
9. `{"max_rows":2}` / `{"max_cols":1}` / `{"max_values":1}` /
   `{"max_chars":10}` on the wider set → READ `truncated=true` and capped rows.
10. `{"op":"load","name":"scores","rows_json":"[...]"}` then `{"op":"list"}`
    → READ the named set listed; profile it by supplying the held name with no
    `rows_json` → READ the stored rows profiled; `{"op":"clear"}` → header reset.
11. `{"list_tabs":true}` → confirm `_update_tabs` kept a single profile tab;
    `{"close_tab":"<id>"}` → close loop.

## Owning dept: **media**
Rationale: it is the missing data-quality gate of the compose loop, beside
`csv_table` (file preview/filter), `data_join` (merging), `field_extract`
(text→rows), `contract_ledger` (key shapes) and `step_check` (one result's
contract) — deterministic stdlib, tab-state, no I/O, no new shared helper.
Queue rank: **first in the media queue** — ahead of `capability_match`,
`step_check`, `contract_diff`, `contract_ledger`, `param_bridge` and
`plan_dryrun`. Those apps select apps, validate plans and check shapes, but all
assume the row-set contents are sound; with dirty keys and mixed types the
compose loop still fails at step 4 and leaves partial staged tabs. This cheap
profiler inspects contents *before* `data_join`/`field_extract` hand-offs and
emits a concrete `on`-key suggestion plus a cleaned `data_join.load` sketch.
Distinct from `step_check` (one step result's required keys/types) and
`contract_ledger` (cross-app key shapes, not values). Proposed by ideate
2026-11-18; pending gate acceptance / not built.
