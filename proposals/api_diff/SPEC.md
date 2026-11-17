# Proposal: `api_diff` (dev)

Status: accepted by gate (2026-11-18) — built by dept/dev (commit 790bcce) and merged to main by gate (2026-11-18); live in `apps/api_diff/`, queued in `queues/dev.md` and `BATCH-QUEUE.md`. See `proposals/README.md`.

## Purpose (the weakness)
The coding loop has strong *local* gates but no **public-surface regression
gate**:

1. **Correctness/safety/style are covered, API breakage is not.** `test_report`
   gives pass/fail, `traceback_explain` localises a crash, `secret_scan` and
   `lint_report` gate safety/style, `diff_review` reads added-line meaning,
   `scope_guard` checks file membership, `commit_message` drafts the message.
   None asks "did this refactor remove or change a public name or signature
   that downstream callers rely on?". A renamed/removed function or a newly
   required parameter passes every existing gate and fails later, in a
   different app's tab — exactly the partial-failure pattern the loop tries to
   avoid.
2. **`call_site_audit` is reactive and needs prior knowledge.** It only checks
   callers when the agent already knows the target `func` and its *new*
   signature. It cannot tell the agent *what changed* between two revisions,
   and it cannot catch a symbol the agent forgot to investigate. It is the
   "who calls it?" check; there is no "what broke?" detector to feed it.
3. **No inspectable before/after in the simulator.** A human stepping through
   cannot see a compact "these 3 public symbols disappeared, 1 signature
   changed" report; they must eyeball two `code_outline` tabs side by side.

`api_diff` is a read-only, deterministic **public-API surface snapshotter and
breaking-change guard**:
- `snapshot` parses path-guarded `.py` files with `ast` (no execution) and
  records public (non-underscore) top-level classes/functions, their signatures
  (required/optional positional counts, keyword names, which keywords have
  defaults), module-level public assignments and `__all__` exports, into a
  tab-authoritative `surface_json`.
- `diff` parses the current surface the same way and compares it to the stored
  snapshot, emitting capped `{name, file, kind, change, detail, risk}` findings
  (`removed` / `signature_changed` / `kind_changed` / `export_removed` /
  `added`), a `safe` flag, `breaking_count`, a ready-to-paste `call_site_audit`
  params sketch per breaking symbol, and a `focus_hint`.
Stdlib (`ast`/`json`/`os`), tab-state, fully human-observable in the simulator.
Distinct from `code_outline` (one revision's structure) and `call_site_audit`
(checks callers of a known signature). No I/O, no new shared helper.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "api_diff",
    "name": "API Diff",
    "description": (
        "Read-only public-API surface snapshot + breaking-change guard: snapshot "
        "public symbols/signatures/exports from path-guarded Python files, then "
        "diff a later revision into capped removed/signature_changed/export_removed "
        "findings with a safe flag and ready-to-paste call_site_audit params. "
        "AST only, no execution, no writes, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧬",
    "parameters": [
        {"name": "op", "type": "string", "description": "snapshot|diff|clear (default snapshot).", "required": False, "default": "snapshot", "enum": ["snapshot", "diff", "clear"]},
        {"name": "path", "type": "string", "description": "Python file or directory root, resolved through the path guard (default working_dir).", "required": False, "default": ""},
        {"name": "name", "type": "string", "description": "Label for the stored baseline (default 'baseline').", "required": False, "default": "baseline"},
        {"name": "surface_state", "type": "string", "description": "JSON of a prior surface snapshot to seed/transplant state (wins over tab state).", "required": False},
        {"name": "file_glob", "type": "string", "description": "Filename glob when path is a directory (default *.py).", "required": False, "default": "*.py"},
        {"name": "exclude_dirs", "type": "list", "description": "Directory names skipped while walking (default .git/__pycache__/venv).", "required": False, "default": [".git", "__pycache__", "venv", ".venv", "node_modules"]},
        {"name": "public_only", "type": "boolean", "description": "Ignore underscore-prefixed symbols (default true).", "required": False, "default": True},
        {"name": "respect_all", "type": "boolean", "description": "When __all__ exists, treat it as the public export set (default true).", "required": False, "default": True},
        {"name": "max_files", "type": "integer", "description": "Max files parsed (1-300).", "required": False, "default": 100},
        {"name": "max_symbols", "type": "integer", "description": "Max surface symbols retained (1-400).", "required": False, "default": 200},
        {"name": "max_findings", "type": "integer", "description": "Max diff findings emitted (1-120).", "required": False, "default": 60},
        {"name": "max_chars", "type": "integer", "description": "Per detail/hint char cap (max 1000).", "required": False, "default": 300},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a snapshot or diff completed (an unsafe diff is valid).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "name", "type": "string", "description": "Baseline label.", "required": False},
        {"name": "symbol_count", "type": "integer", "description": "Symbols in the current (or snapshotted) surface.", "required": False},
        {"name": "previous_count", "type": "integer", "description": "Symbols in the stored baseline (diff only).", "required": False},
        {"name": "added_count", "type": "integer", "description": "Additions found in diff.", "required": False},
        {"name": "removed_count", "type": "integer", "description": "Removals found in diff.", "required": False},
        {"name": "changed_count", "type": "integer", "description": "Signature/kind/export changes found in diff.", "required": False},
        {"name": "findings", "type": "list", "description": "Capped [{name, file, kind, change, detail, risk}] rows, breaking first.", "required": False},
        {"name": "safe", "type": "boolean", "description": "True when no high/medium-risk finding fired.", "required": False},
        {"name": "breaking_count", "type": "integer", "description": "Findings with risk high or medium.", "required": False},
        {"name": "call_site_hints", "type": "list", "description": "Capped ready-to-paste call_site_audit params objects for each breaking callable.", "required": False},
        {"name": "focus_hint", "type": "string", "description": "Ready-to-paste read_from_file params for the first breaking symbol.", "required": False},
        {"name": "surface_json", "type": "string", "description": "Capped JSON of the current surface (paste into surface_state for a new baseline).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when files/symbols/findings/details were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on missing baseline, path-guard denial, syntax error or bad surface_state.", "required": False},
    ],
    "config_schema": [
        {"name": "working_dir", "type": "string", "label": "Working Directory", "description": "Default path root; relative paths resolve against it.", "required": False, "default": "."},
        {"name": "max_files", "type": "integer", "label": "Max Files", "description": "Maximum files parsed (1-300).", "required": False, "default": 100},
        {"name": "max_symbols", "type": "integer", "label": "Max Symbols", "description": "Maximum surface symbols retained (1-400).", "required": False, "default": 200},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per detail/hint char cap (max 1000).", "required": False, "default": 300},
    ],
}
```

## Handler plan (`handler.py`)
- Class `ApiDiffHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`,
  `path_guard`). No cross-app imports, no core edits, no file/shell/network I/O.
- **State:** `surface_json` (the baseline) and `name` are echoed into this
  app's own tab via `_update_tabs` under the same `_tab_label` so they survive
  the per-turn context rebuild (the `code_outline`/`grounding_check`
  tab-authoritative pattern — no new #115 global). An explicit `surface_state`
  param wins for seed/transplant. Harness keys trusted/injected (#107); caps
  via `ctx.get_app_config` with an in-action fallback.
- **Surface extraction (shared by snapshot + diff):** resolve `path` with
  `path_guard.resolve_fs_path(..., app_config=_app_config, expect="file"/"dir",
  must_exist=True)`; denied paths return a clean `path_guard.path_error_result`.
  Walk files (`os.walk`, prune `exclude_dirs`, cap `max_files`), skip NUL/binary
  and oversized files, `ast.parse(source)` (no execution); `SyntaxError` →
  clean error, no partial rows. For each module record:
  - public top-level `FunctionDef`/`AsyncFunctionDef` and `ClassDef` names,
  - for callables a signature descriptor: `{required_pos, optional_pos,
    keywords:[names], kw_defaults:[names], kwonly:[names], varargs, kwargs}`,
  - for classes their public methods with the same descriptor,
  - public module-level assignments (constants) by name,
  - `__all__` entries when `respect_all` is true.
  Cap symbols at `max_symbols`, set `truncated`. `surface_json` is capped JSON
  of this dict.
- **op=snapshot:** store the surface + label, return `symbol_count` and
  `surface_json`. `op=clear` resets the tab.
- **op=diff:** require a baseline (tab state or `surface_state`), else clean
  error. Parse the current surface the same way and compare per symbol key:
  - absent in current → `removed` (risk high);
  - descriptor differs in `required_pos`/`optional_pos`/keyword names/
    `kw_defaults`/`varargs`/`kwargs` → `signature_changed` (risk high if a
    required param appeared or a keyword/default disappeared, else medium);
  - `function` ↔ `class` → `kind_changed` (risk high);
  - name present in baseline `__all__` but absent now → `export_removed` (high);
  - new symbol → `added` (risk low, informational).
  Sort breaking (high/medium) before low; cap at `max_findings`.
  `safe = (breaking_count == 0)`.
- **Hints:** for each breaking callable emit a ready-to-paste
  `call_site_audit` params object using the *baseline* signature:
  `{"op":"audit","func":<name>,"required_pos":<old>,"optional_pos":<old>,
  "keywords":<old>,"required_keywords":[<old keywords without defaults>]}`.
  `focus_hint` = ready-to-paste `read_from_file` params for the first breaking
  symbol's file. Cap hint text at `max_chars`.
- **generate_interface:** `interface.build_interface` — header
  `[api_diff] (label)`, `Base: <name>  Symbols: <n>/<prev>  Safe: <yes/no> 
  Breaking: <k>`, capped `change: name (risk, detail)` rows and a
  `Focus: <focus_hint>` hint via `output.truncate_lines` (~50 lines).
  Empty hint: `execute with {"op":"snapshot","path":"apps"}` then edit a file
  and `execute with {"op":"diff","path":"apps"}`.
- **get_action_summary:** `api_diff: safe=<yes/no> breaking=<k> symbols=<n>`.
- **Safety:** deterministic, read-only, stdlib only; AST parse, never import or
  execute target files; no writes, no network, no secrets; path-guarded reads,
  bounded files/symbols/findings/chars. Never mutates a tab other than its own.
  No new shared helper (reuses `interface`/`output`/`path_guard`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `api_diff`.
2. `{"open_app": "api_diff", "params": {}}` → READ header + "Not executed
   yet" hint.
3. `{"op":"snapshot","path":"<tmp module dir>"}` with 3 public functions →
   READ `symbol_count=3` and a `surface_json` sketch.
4. In the same temp dir, add a required parameter to one function, rename a
   second away, and delete a third (via `write_to_file`/`edit_file`) →
   `{"op":"diff"}` → READ `safe=false`, `breaking_count=3`, `findings` with
   `signature_changed`/`removed`/`removed`, and three `call_site_hints` using
   the OLD signatures.
5. `{"op":"diff"}` again with no further edits → READ `safe=true`, no breaking
   findings, `added_count=0`.
6. Start with a module declaring `__all__`, snapshot, then remove one name from
   `__all__` → READ an `export_removed` finding.
7. `{"public_only": false}` → READ private symbols included in `symbol_count`.
8. `{"path": "/etc/passwd"}` → READ a clean path-guard denial; a file with a
   syntax error → READ a clean `success=False` error, no partial findings.
9. `{"op":"diff"}` with no baseline (after `clear`) → READ a clean error; seed
   via `surface_state` pasted from step 3 → diff works again.
10. `{"max_files":1}` / `{"max_symbols":2}` / `{"max_findings":1}` /
    `{"max_chars":10}` → READ `truncated=True` and capped output;
    `{"list_tabs": true}` → confirm one api_diff tab; `{"close_tab": "<id>"}`
    → close loop.

## Owning dept: **dev**
Rationale: it is the missing public-surface regression gate of the coding loop,
beside `diff_review` (diff meaning), `scope_guard` (file scope) and
`call_site_audit` (known-signature caller check) — AST-only, path-guarded,
tab-state, no new shared helper.
Queue rank: **first in the dev queue** — dev is fully built/idle, and this is
the remaining pre-commit blind spot: every existing gate can pass while a
public name or signature silently disappears, so downstream apps break on a
later turn. It feeds `call_site_audit` the exact old signature to check, so the
two gates chain rather than overlap.
