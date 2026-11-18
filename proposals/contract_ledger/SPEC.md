# Proposal: `contract_ledger` (media)

Status: accepted by gate (2026-11-18) — built by dept/media (commits ab7c246 + 6b7ec4c; media-check #6781 per-app verdict PASS) and merged to main by gate (2026-11-18, merge 1f41485); live in `apps/contract_ledger/`, checked off in `BATCH-QUEUE.md` and listed in README. Gate's post-merge `tests/sim_observe.py` (exit 0, all manifests OK, 91 catalog apps) is the final proof. See `proposals/README.md`.

## Purpose (the weakness)
"Composing existing apps" is the loop where agents are weakest today, because
they cannot remember **what each app actually accepts and returns**:

1. **The catalog does not carry contracts.** The `__list_apps__` system tab
   shows each app's `app_id`, `name` and `description` only — not its
   `parameters` keys or `outputs` keys. When building a `workflow` recipe, the
   agent must guess which `{{label.field}}` tokens a step produces, even though
   every app's manifest already declares `accepts`/`produces` shapes.
2. **The pending adapters demand schemas nobody records.** `param_bridge`
   (pending) needs a hand-written `mapping_json`; `plan_dryrun` (pending) needs
   hand-written `samples_json`/`produces_json`. Agents assemble these from
   scratch on every turn (VISION.md lens #3), and because they are guessed
   rather than observed, the resulting plan fails at step 4 and leaves partial
   staged tabs — the exact failure the compose-governance apps exist to avoid.
3. **No cross-turn memory of observed I/O.** `handoff_card` stores named scalar
   values, `run_log` (pending) logs events, and `stage_digest` digests tab text;
   none of them records "app X, when run with these params, returned these
   result keys." So the same shape is re-derived every composition.

`contract_ledger` is a per-agent **tab-state registry of observed app I/O
contracts**: `observe` records `{app_id, label?, params, result_json}` and
derives capped `accepts`/`produces` key lists plus a last sample; `list`/`get`
inspect them; `suggest` resolves `{{label.field}}` tokens against observed
producers and emits ready-to-paste `produces_json`/`samples_json` for
`plan_dryrun` and a `mapping_json` for `param_bridge`. Stdlib (`json`/`re`),
tab-state only, no I/O, fully human-observable in the simulator. Distinct from
the `__list_apps__` catalog (names/descriptions, no I/O keys), `handoff_card`
(named values, not schemas), `run_log` (event log, not shapes) and
`plan_dryrun`/`param_bridge` (which consume the schemas this produces). No new
shared helper.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "contract_ledger",
    "name": "Contract Ledger",
    "description": (
        "Per-agent tab-state registry of observed app I/O contracts for composing "
        "apps: record {app_id, params, result_json} observations, derive accepts/"
        "produces key lists, resolve {{label.field}} tokens and emit ready-to-paste "
        "plan_dryrun samples/produces and param_bridge mapping_json. Offline, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "📒",
    "parameters": [
        {"name": "op", "type": "string", "description": "observe|list|get|suggest|forget|clear (default list).", "required": False, "default": "list", "enum": ["observe", "list", "get", "suggest", "forget", "clear"]},
        {"name": "app_id", "type": "string", "description": "App id for op=observe/get/forget.", "required": False},
        {"name": "label", "type": "string", "description": "Optional tab_label the observation came from (default app_id).", "required": False, "default": ""},
        {"name": "params", "type": "string", "description": "JSON object of params passed to the app (op=observe); keys become accepts.", "required": False, "default": "{}"},
        {"name": "result_json", "type": "string", "description": "JSON object of the app result (op=observe); top-level keys become produces.", "required": False, "default": "{}"},
        {"name": "deep", "type": "boolean", "description": "Also index one level of nested dict keys as label.key (default false).", "required": False, "default": False},
        {"name": "tokens", "type": "string", "description": "Comma-separated {{label.field}} tokens for op=suggest.", "required": False, "default": ""},
        {"name": "observations_state", "type": "string", "description": "Capped JSON registry seed/transplant; wins over tab state when supplied.", "required": False},
        {"name": "max_records", "type": "integer", "description": "Max app records held (1-80).", "required": False, "default": 30},
        {"name": "max_keys", "type": "integer", "description": "Max accepts/produces keys per record (1-60).", "required": False, "default": 24},
        {"name": "max_rows", "type": "integer", "description": "Max rows per list/suggest output (1-80).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per sample/sketch char cap (max 2000).", "required": False, "default": 400},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op was applied to the registry.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "record_count", "type": "integer", "description": "App records held after the op.", "required": False},
        {"name": "app_count", "type": "integer", "description": "Distinct app ids observed.", "required": False},
        {"name": "records", "type": "list", "description": "Capped [{app_id, labels, accepts, produces}] rows for list/get.", "required": False},
        {"name": "suggestions", "type": "list", "description": "Capped [{token, app_id, label, key, sample}] rows for suggest.", "required": False},
        {"name": "unresolved", "type": "list", "description": "Capped token strings with no observed producer.", "required": False},
        {"name": "dryrun_params", "type": "dict", "description": "Ready-to-paste plan_dryrun params {samples_json, produces_json} from resolved tokens.", "required": False},
        {"name": "bridge_params", "type": "dict", "description": "Ready-to-paste param_bridge params {source_json, mapping_json} for the first resolved token.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when records/keys/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, missing app_id or unknown op.", "required": False},
    ],
    "config_schema": [
        {"name": "max_records", "type": "integer", "label": "Max Records", "description": "Maximum app records held (1-80).", "required": False, "default": 30},
        {"name": "max_keys", "type": "integer", "label": "Max Keys", "description": "Maximum accepts/produces keys per record (1-60).", "required": False, "default": 24},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Maximum rows per list/suggest output (1-80).", "required": False, "default": 20},
    ],
}
```

## Handler plan (`handler.py`)
- Class `ContractLedgerHandler(AppHandler)`; imports only
   `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
   No cross-app imports, no core edits, no file/shell/network I/O, no writes to
   other tabs.
- **State:** tab-authoritative, like `handoff_card`/`source_notebook` — the
   registry is stored as a compact JSON string in this app's own tab and echoed
   via `_update_tabs` under the same `_tab_label`; an explicit
   `observations_state` param wins for seed/transplant. No module-global ledger
   (no new #115 instance). Harness keys trusted/injected (#107); caps via
   `ctx.get_app_config` with an in-action fallback.
- **Record shape:** `{app_id, labels: [...], accepts: [...], produces: [...],
   samples: {key: sample_value}}`. Keys are top-level dict keys of `params` /
   `result_json`; with `deep=true`, one level of nested dict keys is added as
   `parent.child`. Keys and samples are char-capped; records capped at
   `max_records`, keys at `max_keys`. Re-observing an existing app merges keys
   (dedup, order-preserving) and replaces the sample rather than appending a
   duplicate row.
- **Ops:**
  - `observe`: require a non-empty `app_id`; parse `params`/`result_json` as
    capped JSON objects (a non-object is a clean error); derive keys; merge into
    the registry.
  - `list` / `get`: emit capped `records` rows; `get` filters by `app_id`
    (unknown id → empty list, not an error).
  - `forget` / `clear`: drop one record or reset the registry.
  - `suggest`: split `tokens` on commas; parse each `{{label.field}}` (or bare
    `label.field`), find records whose `labels` contain `label` and whose
    `produces` contains `field` (or `label.field` when nested); emit
    `{token, app_id, label, key, sample}` rows, collect `unresolved` tokens, and
    build `dryrun_params = {"samples_json": <json of {label: {field: sample}}>,
    "produces_json": <json of {label: {field: "<type>"}}>}` from resolved rows
    (type inferred from the sample: string/integer/number/boolean/list/object).
    `bridge_params = {"source_json": <first resolved sample as a JSON object>,
    "mapping_json": <json of [{target: "<suggested>", source_path: "<key>",
    type: "<inferred>"}]>}` for the first resolved token. Empty when nothing
    resolves.
- **generate_interface:** `interface.build_interface` — header
   `[contract_ledger] (label)`, `Apps: <n>  Records: <r>  Suggested: <s> 
   Unresolved: <u>`, capped `app_id: accepts[a,b] produces[x,y]` rows, capped
   `token -> app_id.label.key` rows, and a `Dryrun: <dryrun_params>` /
   `Bridge: <bridge_params>` hint via `output.truncate_lines` (~50 lines).
   Empty hint: `execute with {"op":"observe","app_id":"fetch_url","label":"page","params":"{\"url\":\"https://example.com\"}","result_json":"{\"success\":true,\"status\":200,\"body\":\"hello\"}"}`.
- **get_action_summary:** `contract_ledger: op=<op> apps=<n> suggested=<s> unresolved=<u>`.
- **Safety:** deterministic, tab-state only, stdlib (`json`/`re`); no file,
   shell, network or execution I/O; never mutates a tab other than its own; no
   dependency on the unlanded `_lib/tabs.py` helper (a future version may use it
   to auto-populate observations, but nothing here requires it); no new shared
   helper (reuses `interface`/`output`). Bounded records/keys/rows/chars.
- **Distinctness:** unlike `__list_apps__` it stores *I/O keys*, not prose;
   unlike `handoff_card` it stores *schemas*, not values; unlike `run_log` it is
   a contract index, not an event stream; it *feeds* `plan_dryrun`/`param_bridge`
   rather than overlapping them.

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `contract_ledger`.
2. `{"open_app": "contract_ledger", "params": {}}` → READ header + "Not
   executed yet" hint.
3. `observe` an app with `params={"url":...,"max_chars":...}` and
   `result_json={"success":true,"status":200,"body":"hello"}` → READ a record
   with `accepts=[url,max_chars]`, `produces=[success,status,body]` and a sample.
4. `observe` a second app (`html_to_text` producing `text`) → `list` → READ two
   records; `get(app_id=...)` → READ only that record.
5. Re-observe the first app with one new result key → READ the keys merged into
   one record (no duplicate row) and the sample updated.
6. `suggest` with tokens `page.body,page.status` → READ `suggestions` resolving
   both to the first app, `unresolved=[]`, and a `dryrun_params` containing
   `samples_json`/`produces_json`.
7. Paste `dryrun_params` into `plan_dryrun` → READ the rehearsal with resolved
   values (hand-off check); paste `bridge_params` into `param_bridge` → READ the
   mapping (hand-off check).
8. `suggest` with an unknown token → READ it in `unresolved` and absent from
   `dryrun_params`.
9. `deep=true` with a nested `result_json` → READ `parent.child` keys indexed.
10. `{"result_json":"not json"}` and an `observe` with no `app_id` → READ clean
    `success=False` errors; `forget` / `clear` → READ record count drop/reset.
11. `{"max_records":1}` / `{"max_keys":2}` / `{"max_rows":1}` on a larger
    registry → READ `truncated=True` and capped rows.
12. `{"list_tabs":true}` → confirm `_update_tabs` kept a single ledger tab;
    `{"close_tab":"<id>"}` → close loop.

## Owning dept: **media**
Rationale: it is the missing I/O-contract memory of the compose loop, beside
`handoff_card` (named values), `workflow`/`recipe_book` (define and run plans),
`plan_validate` (static shape), and the pending `param_bridge`/`plan_dryrun`
(which consume the schemas it produces) — stdlib, tab-state, no I/O, no new
shared helper.
Queue rank: **first in the media queue — ahead of the existing `param_bridge`
(first) and `plan_dryrun` (second) lines, which become second and third**. This
is the foundational prerequisite those adapters are missing: they require hand
supplied `mapping_json`/`samples_json`/`produces_json` that no app records
today. Recording observed app I/O once per app amortizes it across turns and
lets the compose-governance apps (`run_log`, `run_budget`, `failure_recovery`,
`context_audit`, `run_checkpoint`) operate on a plan that does not fail for a
guessed field name.
