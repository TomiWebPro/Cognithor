# Proposal: `contract_diff` (media)

Status: accepted by gate (2026-11-18) — built by dept/media (commits 00540c6 + 6b7ec4c; media-check #6781 per-app verdict PASS) and merged to main by gate (2026-11-18, merge 1f41485); live in `apps/contract_diff/`, checked off in `BATCH-QUEUE.md` and listed in README. Gate's post-merge `tests/sim_observe.py` (exit 0, all manifests OK, 91 catalog apps) is the final proof. See `proposals/README.md`.

## Purpose (the weakness)
"Composing existing apps" is where agents are weakest, and the compose
governance stack still has no answer to one question: **did an app's I/O shape
change out from under my recipe?**

1. **A recorded contract is a snapshot, not a baseline.** `contract_ledger`
   records each app's observed `accepts`/`produces` keys once and suggests tokens
   from them, but it stores only the latest shape. If `fetch_url` stops returning
   `status` or `field_extract` renames `rows`, the ledger silently overwrites the
   old shape — so no app remembers what the recipe was originally written
   against.
2. **Every composition validator trusts a hand-supplied schema.** `plan_dryrun`,
   `param_bridge` and `plan_validate` all validate against a `samples_json` /
   `mapping_json` / `schema_json` the agent supplies *today*. None compares it to
   the shape a step actually produced before, so a removed or retyped field is
   only caught at runtime — step 4 fails and leaves partial staged tabs, the
   exact failure these apps exist to prevent.
3. **Source-level API diff is the wrong lens.** `api_diff` detects public symbol
   changes in `.py` files via AST; it says nothing about the *runtime result
   keys* an app emits, which is what `{{label.field}}` tokens in a `workflow`
   actually bind to. A harmless-looking refactor can drop a result key and break
   every downstream step without touching any cross-file call site.

`contract_diff` is a read-only, deterministic **app-I/O contract differ** for
composed runs: given a capped `baseline_json` (a prior contract, e.g. a
`contract_ledger` record) and `observed_json` (the current params/result shape),
infer types from sample values, find `added` / `removed` / `retyped` / suggested
`renamed` keys, emit a `breaking` flag with severity and a
`compatible_score`, and produce ready-to-paste `param_bridge.mapping_json` and
`plan_dryrun.samples_json` fixes that remap old tokens to new keys. Stdlib
`json`, tab-state, fully human-observable in the simulator. Distinct from
`api_diff` (source symbols), `contract_ledger` (single-shape registry, no
version comparison), `param_bridge` (single-hop data adapter) and `plan_dryrun`
(whole-plan rehearsal). No I/O, no new shared helper.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "contract_diff",
    "name": "Contract Diff",
    "description": (
        "Read-only app I/O contract differ for composed runs: compare a baseline "
        "shape to an observed shape, infer types, report added/removed/retyped/"
        "renamed keys with a breaking flag and compatible score, and emit "
        "ready-to-paste param_bridge/plan_dryrun fixes. Offline, stdlib, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧾",
    "parameters": [
        {"name": "op", "type": "string", "description": "diff|clear (default diff).", "required": False, "default": "diff", "enum": ["diff", "clear"]},
        {"name": "baseline_json", "type": "string", "description": "JSON object of the prior shape {key: sample_value} (e.g. a contract_ledger record's produces). Primary input.", "required": False},
        {"name": "observed_json", "type": "string", "description": "JSON object of the current shape {key: sample_value}. Primary input.", "required": False},
        {"name": "side", "type": "string", "description": "produces|accepts|both — which side drives breaking severity (default both).", "required": False, "default": "both", "enum": ["produces", "accepts", "both"]},
        {"name": "infer_types", "type": "boolean", "description": "Infer key types from sample values for retype detection (default true).", "required": False, "default": True},
        {"name": "strict_types", "type": "boolean", "description": "Treat int-vs-float and list-vs-object as retypes (default false).", "required": False, "default": False},
        {"name": "rename_similarity", "type": "string", "description": "Name similarity 0-1 above which a removed+added pair is suggested as a rename (default 0.8). String: validated in handler.", "required": False, "default": "0.8"},
        {"name": "max_keys", "type": "integer", "description": "Max keys per side consumed (1-200).", "required": False, "default": 80},
        {"name": "max_rows", "type": "integer", "description": "Max rows per list output (1-100).", "required": False, "default": 24},
        {"name": "max_chars", "type": "integer", "description": "Per sketch/reason char cap (1-1000).", "required": False, "default": 240},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when both shapes parsed and diffed (findings are a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "baseline_keys", "type": "integer", "description": "Keys in the baseline shape.", "required": False},
        {"name": "observed_keys", "type": "integer", "description": "Keys in the observed shape.", "required": False},
        {"name": "breaking_count", "type": "integer", "description": "Findings that break downstream tokens.", "required": False},
        {"name": "breaking", "type": "boolean", "description": "True when at least one breaking finding exists.", "required": False},
        {"name": "compatible_score", "type": "integer", "description": "Rounded 0-100 share of baseline keys still present with compatible type.", "required": False},
        {"name": "added", "type": "list", "description": "Capped [{key, sample, type}] rows present only in observed.", "required": False},
        {"name": "removed", "type": "list", "description": "Capped [{key, sample, type, reason}] rows present only in baseline (breaking on produces/both).", "required": False},
        {"name": "retyped", "type": "list", "description": "Capped [{key, before_type, after_type, reason}] rows.", "required": False},
        {"name": "renamed", "type": "list", "description": "Capped [{from_key, to_key, similarity}] suggestions for likely renames.", "required": False},
        {"name": "bridge_params", "type": "dict", "description": "Ready-to-paste param_bridge params {source_json, mapping_json} remapping old keys to new/renamed keys.", "required": False},
        {"name": "dryrun_params", "type": "dict", "description": "Ready-to-paste plan_dryrun params {samples_json, produces_json} keyed by the baseline token names with new samples/types.", "required": False},
        {"name": "focus_hint", "type": "string", "description": "Ready-to-paste read_from_file/code_grep hint for the app whose shape changed (empty when clean).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when keys/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty/malformed shapes, non-object JSON or bad rename_similarity.", "required": False},
    ],
    "config_schema": [
        {"name": "side", "type": "string", "label": "Side", "description": "produces|accepts|both drives breaking severity (default both).", "required": False, "default": "both"},
        {"name": "strict_types", "type": "boolean", "label": "Strict Types", "description": "Treat int-vs-float and list-vs-object as retypes.", "required": False, "default": False},
        {"name": "rename_similarity", "type": "string", "label": "Rename Similarity", "description": "Name similarity 0-1 for rename suggestions (default 0.8).", "required": False, "default": "0.8"},
        {"name": "max_keys", "type": "integer", "label": "Max Keys", "description": "Maximum keys per side (1-200).", "required": False, "default": 80},
    ],
}
```

## Handler plan (`handler.py`)
- Class `ContractDiffHandler(AppHandler)`; imports only
   `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
   No cross-app imports, no core edits, no file/shell/network I/O, no writes to
   other tabs.
- **State:** the last diff summary is echoed into this app's own tab via
   `_update_tabs` (the `contract_ledger`/`handoff_card` tab-authoritative pattern
   — no new #115 global). `op=clear` resets. Harness keys trusted/injected
   (#107); caps via `ctx.get_app_config` with an in-action fallback.
- **Input:** `op=diff` requires `baseline_json` and `observed_json`, each a JSON
   *object* mapping key → sample value, capped at `max_keys`. A non-object, a
   missing side, or a non-numeric / out-of-range `rename_similarity` is a clean
   `success=False` error. Values may be any JSON scalar/list/dict; a char-capped
   repr is kept as `sample`.
- **Type inference:** with `infer_types=true`, infer `string`/`integer`/`number`/
   `boolean`/`list`/`object`/`null` from each sample (booleans checked before
   ints; `int` vs `float` only differs when `strict_types=true`; likewise a
   list-vs-object mismatch is soft when `strict_types=false`). With
   `infer_types=false`, compare exact sample reprs instead.
- **Diff:** `added = observed_keys - baseline_keys`; `removed =
   baseline_keys - observed_keys`; `retyped = common keys whose type differs`
   (capped). For each `removed`×`added` pair, compute name similarity
   (`difflib.SequenceMatcher`-style on folded key names, stdlib `difflib` is
   allowed) and emit a `renamed` suggestion above `rename_similarity`, removing
   that pair from the plain removed/added rows. Breaking severity: `removed` and
   `retyped` are breaking when `side` is `produces` or `both`; on the `accepts`
   side `added` is the breaking direction (a new required param); `renamed`
   inherits the severity of the direction it replaces. `breaking_count` counts
   breaking findings, `breaking = breaking_count > 0`,
   `compatible_score = round(100 * (baseline keys still present with compatible
   type) / baseline_keys)`.
- **Hand-off:** `bridge_params = {"source_json": <observed shape as JSON>,
   "mapping_json": <json list of [{target: "<old key>", source_path: "<new or
   renamed key>", type: "<inferred type>"}] for every baseline key that moved or
   changed>}` ready for `param_bridge`; `dryrun_params = {"samples_json": <json
   of {old_key: observed_sample} so old {{label.field}} tokens keep resolving>,
   "produces_json": <json of {old_key: new_type}>}` ready for `plan_dryrun`.
   Both empty when `breaking=false`. `focus_hint` points `read_from_file`/
   `code_grep` at the app whose shape changed (taken from an optional `app_id`
   param when supplied), empty when clean.
- **generate_interface:** `interface.build_interface` — header
   `[contract_diff] (label)`, `Baseline: <b>  Observed: <o>  Breaking: <n>
   Compatible: <s>%`, capped `removed: <key> (<type>)` / `retyped: <key>
   <before>-><after>` / `renamed: <from>-><to>` / `added: <key>` rows, and a
   `Bridge: <bridge_params>` hint via `output.truncate_lines` (~50 lines).
   Empty hint: `execute with {"baseline_json":"{\"success\":true,\"status\":200,\"body\":\"hi\"}","observed_json":"{\"success\":true,\"body\":\"hi\"}"}`.
- **get_action_summary:** `contract_diff: breaking=<n> compatible=<s>% added=<a> removed=<r>`.
- **Safety:** deterministic, read-only, stdlib only (`json`/`re`/`difflib`);
   no I/O, no writes, no execution, no network, no secrets; bounded
   keys/rows/chars and rename-pair comparisons. Never mutates a tab other than
   its own. No new shared helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `contract_diff`.
2. `{"open_app": "contract_diff", "params": {}}` → READ header + "Not executed
   yet" hint.
3. Identical shapes → READ `breaking_count=0`, `compatible_score=100`,
   `breaking=false`, empty `bridge_params`.
4. `observed` drops `status` from `{success,status,body}` → READ a `removed` row
   for `status`, `breaking=true`, `bridge_params`/`dryrun_params` populated.
5. Paste `bridge_params` into `param_bridge` and `dryrun_params` into
   `plan_dryrun` → READ the old `{{label.status}}` token still resolving from
   the new shape (hand-off checks).
6. A key retyped from integer `200` to string `"200"` → READ a `retyped` row
   `integer->string`; with `{"strict_types":false}` a float-vs-int change → READ
   no retype; with `true` → READ a retype.
7. `body` renamed to `text` → READ a `renamed` suggestion `body->text` (no plain
   removed/added rows); set `{"rename_similarity":"1.0"}` → READ it fall back to
   separate removed/added rows.
8. `{"side":"accepts"}` with an added key → READ it as breaking (new required
   param); `{"side":"produces"}` with the same added key → READ it as non-breaking
   `added`.
9. `{"baseline_json":"not json"}`, `{"observed_json":"[1,2]"}` (non-object), and
   `{"rename_similarity":"1.5"}` → READ clean `success=False` errors.
10. `{"max_keys":1}` / `{"max_rows":1}` on larger shapes → READ `truncated=True`
    and capped rows; `{"op":"clear"}` → header reset.
11. `{"list_tabs":true}` → confirm `_update_tabs` kept a single diff tab;
    `{"close_tab":"<id>"}` → close loop.

## Owning dept: **media**
Rationale: it is the missing drift-detection gate of the compose loop, beside
`contract_ledger` (single-shape registry), `param_bridge` (single-hop adapter),
`plan_dryrun` (whole-plan rehearsal) and `api_diff` (source-level, not runtime
I/O) — stdlib, tab-state, no I/O, no new shared helper. Queue rank: **first in
the media queue — ahead of `contract_ledger` (becomes second), `param_bridge`
(third) and `plan_dryrun` (fourth)**. It consumes a baseline from
`contract_ledger`'s recorded shape (or any pasted prior shape) and tells the
agent *whether the contract is still valid* before it invests in adapting; the
recorded shape and the downstream adapters then follow in order. Distinct from
`api_diff` (AST symbols, not result keys) and `contract_ledger` (one shape, no
comparison).
