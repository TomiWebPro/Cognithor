# Proposal: `call_site_audit` (dev)

Status: accepted by gate (2026-11-17) — built by dept/dev and merged to main by gate (2026-11-17); live in `apps/call_site_audit/`. See `proposals/README.md`.

## Purpose (the weakness)
The coding loop now has gates for correctness (`test_selector`→`test_report`),
diagnosis (`traceback_explain`), safety (`secret_scan`), style (`lint_report`),
diff meaning (`diff_review`), change scope (`scope_guard`) and messaging
(`commit_message`). It has **no gate for call-site compatibility after a
signature change**:

1. **A changed signature breaks callers silently.** `diff_review` flags
   "public-signature changes without an accompanying test file", but never
   checks whether existing callers were updated. An agent adds a required
   parameter or renames a keyword, updates the definition, and commits — leaving
   every other call site broken. The failure only surfaces later at runtime.
2. **Location tools don't reason about arity.** `code_grep` finds textual call
   sites (`file:line`) but does not count arguments or validate keywords;
   `code_outline` gives module-level importers, not individual call expressions.
   The agent must manually re-open and re-count each call every turn, with the
   context rebuilt each time (VISION.md lens #3).
3. **Cannot see caller safety in the simulator.** A human stepping through the
   diff sees "signature changed" but no compact list of which calls are now
   valid vs. too-many-positional / missing-required / unknown-keyword.

`call_site_audit` is a read-only, deterministic **call-site auditor**: given a
target function name and its new signature (required/optional positional count
and allowed/required keyword names, explicit or derived from a pasted diff),
scan path-guarded working-dir Python files with `ast`, find calls to that name,
classify each `{ok, too_many_positional, missing_required, unknown_keyword,
unresolved}`, emit capped `{file, line, status, reason, snippet}` rows, a `safe`
flag and a ready-to-paste `read_from_file` focus hint for the first unsafe call.
It does **not** edit code — the agent fixes callers then runs
`test_selector`/`test_report`/`diff_review`/`git`. Stdlib `ast`/`os` + path_guard,
tab-state, fully human-observable. Distinct from `code_grep` (text search),
`code_outline` (structure/imports) and `diff_review` (flags the change, not the
callers). No execution, no new shared helper.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "call_site_audit",
    "name": "Call Site Audit",
    "description": (
        "Read-only AST call-site auditor: given a target function name and its "
        "new signature, scan path-guarded Python files for calls and classify "
        "each ok/too_many_positional/missing_required/unknown_keyword/"
        "unresolved, with a safe flag and a ready-to-paste read_from_file hint. "
        "No execution, no writes, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "📞",
    "parameters": [
        {"name": "op", "type": "string", "description": "audit|clear (default audit).", "required": False, "default": "audit", "enum": ["audit", "clear"]},
        {"name": "func", "type": "string", "description": "Target function name (or attribute) whose calls are checked.", "required": False, "default": ""},
        {"name": "required_pos", "type": "integer", "description": "Required positional params in the new signature (0-32).", "required": False, "default": 0},
        {"name": "optional_pos", "type": "integer", "description": "Additional optional positional params (0-32).", "required": False, "default": 0},
        {"name": "keywords", "type": "list", "description": "Allowed keyword parameter names in the new signature.", "required": False, "default": []},
        {"name": "required_keywords", "type": "list", "description": "Keyword params that must be supplied at every call.", "required": False, "default": []},
        {"name": "module", "type": "string", "description": "Optional qualifier: only match calls like <module>.<func> (default any).", "required": False, "default": ""},
        {"name": "paths", "type": "string", "description": "Comma-separated relative files/dirs to scan (default whole working_dir).", "required": False, "default": ""},
        {"name": "working_dir", "type": "string", "description": "Base dir for relative paths (default runner working_dir).", "required": False, "default": ""},
        {"name": "file_glob", "type": "string", "description": "Filename glob for scanned files (default *.py).", "required": False, "default": "*.py"},
        {"name": "exclude_dirs", "type": "list", "description": "Dir names skipped while walking (default .git/__pycache__/venv).", "required": False, "default": [".git", "__pycache__", "venv", ".venv", "node_modules"]},
        {"name": "max_files", "type": "integer", "description": "Max files parsed (1-200).", "required": False, "default": 80},
        {"name": "max_findings", "type": "integer", "description": "Max findings emitted (1-200).", "required": False, "default": 80},
        {"name": "max_chars", "type": "integer", "description": "Per snippet/reason char cap (max 1000).", "required": False, "default": 300},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when an audit completed (an unsafe result is valid).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "func", "type": "string", "description": "Target function checked.", "required": False},
        {"name": "safe", "type": "boolean", "description": "True when no unsafe call sites were found.", "required": False},
        {"name": "scanned_files", "type": "integer", "description": "Number of files parsed.", "required": False},
        {"name": "call_count", "type": "integer", "description": "Matching call expressions found.", "required": False},
        {"name": "ok_count", "type": "integer", "description": "Calls classified ok.", "required": False},
        {"name": "unsafe_count", "type": "integer", "description": "Calls classified unsafe (any non-ok, non-unresolved status).", "required": False},
        {"name": "findings", "type": "list", "description": "Capped [{file, line, status, reason, snippet}] rows, unsafe first.", "required": False},
        {"name": "unsafe_files", "type": "list", "description": "Capped distinct files having an unsafe call.", "required": False},
        {"name": "focus_hint", "type": "string", "description": "Ready-to-paste read_from_file params for the first unsafe call.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when files/findings/snippets were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on missing/invalid func, path-guard denial or no files.", "required": False},
    ],
    "config_schema": [
        {"name": "max_files", "type": "integer", "label": "Max Files", "description": "Maximum files parsed (1-200).", "required": False, "default": 80},
        {"name": "max_findings", "type": "integer", "label": "Max Findings", "description": "Maximum findings emitted (1-200).", "required": False, "default": 80},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per snippet/reason char cap (max 1000).", "required": False, "default": 300},
    ],
}
```

## Handler plan (`handler.py`)
- Class `CallSiteAuditHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`path_guard`,
  `interface`, `output`); stdlib `ast`, `os`, `re`. No cross-app imports, no
  core edits, no execution, no shell, no writes, no network.
- **State:** last audit summary echoed into this app's own tab via
  `_update_tabs` under the same `_tab_label` so it survives context rebuild
  (the `code_outline`/`scope_guard` tab-authoritative pattern — no new #115
  global). An explicit `audit_state` param wins so a human can seed/transplant
  state. Harness keys trusted/injected (#107); caps via `ctx.get_app_config`
  with an in-action fallback.
- **Input:** `op=audit` requires an identifier-ish `func` (else clean error).
  Resolve `working_dir` and each `paths` entry through
  `apps/_lib/path_guard.resolve_fs_path`, rejecting outside-root paths with a
  clean `success=False` denial. Walk files matching `file_glob`, skip
  `exclude_dirs` and binary/oversized files, cap `max_files`.
- **Parse & classify:** parse each file with `ast.parse` (a `SyntaxError` file
  is skipped with a count note, not a crash). Walk `ast.Call` nodes whose
  `func` is an `ast.Name` (id == `func`) or an `ast.Attribute` (attr == `func`,
  and base name == `module` when `module` is set). For each call:
  - `n_pos = len(node.args)` ignoring starred args; if any starred/`**kwargs`
    argument is present, mark `unresolved` (counted, not unsafe).
  - `kws = [kw.arg for kw in node.keywords if kw.arg]`; a `**` expansion
    (`kw.arg is None`) → `unresolved`.
  - Status, in order: `n_pos > required_pos + optional_pos` →
    `too_many_positional`; `n_pos < required_pos` or any name in
    `required_keywords` missing from `kws` → `missing_required`; any `kw` not
    in `keywords` ∪ `required_keywords` → `unknown_keyword`; else `ok`.
  - `reason` cites actual vs. expected counts / names; `snippet` = the capped
    source line at `node.lineno` (read within the path guard).
- **Result:** `safe = (unsafe_count == 0)`; an unsafe verdict is `success=True`.
  Findings sorted unsafe-first then by file:line, capped `max_findings`;
  `unsafe_files` deduped; `focus_hint` = ready-to-paste `{"filePath": "<file>",
  "max_chars": 2000}` params for the first unsafe call (a human reads the
  cited line). `op=clear` resets the tab.
- **generate_interface:** `interface.build_interface` — header
  `[call_site_audit] (label)`, `Func: <func>(...)  Files: N  Calls: C  Safe: yes/no  Unsafe: U`,
  capped `<file>:<line> <status> — <reason>` rows and a `Focus: <focus_hint>`
  hint via `output.truncate_lines` (~50 lines). Empty hint:
  `execute with {"func": "process", "required_pos": 2, "keywords": ["retries"], "paths": "core, apps"}`.
- **get_action_summary:** `call_site_audit: <func> safe=<bool> calls=C unsafe=U`.
- **Safety:** deterministic, read-only, stdlib only; AST parsing only (never
  executes scanned code), path-guarded reads, no shell/network/writes/execution,
  no secrets; bounded files/findings/snippets. Never mutates another tab. No
  new shared helper (reuses `path_guard`/`interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `call_site_audit`.
2. `{"open_app": "call_site_audit", "params": {}}` → READ header + "Not executed
   yet" hint.
3. Seed working-dir file `mod.py` defining `process(a, b=1, *, c=2)` with calls:
   `process(1, 2, c=3)` (ok), `process(1, 2, 3)` (too_many_positional),
   `process()` (missing_required), `process(1, d=4)` (unknown_keyword),
   `process(*args)` (unresolved).
4. `audit` with `func="process"`, `required_pos=1`, `optional_pos=1`,
   `keywords=["b", "c"]`, `paths="mod.py"` → READ rows with the expected
   statuses, `Safe: no`, `Unsafe: 3`, and a `read_from_file` `focus_hint`.
5. `{"required_keywords": ["c"]}` → READ `process(1, 2)` flip from ok to
   `missing_required` with the reason naming `c`.
6. `{"module": "mod"}` on `other.process(...)` calls → READ those calls no
   longer matched (call_count drops).
7. `{"paths": "/etc/passwd"}` and an absolute outside path → READ clean
   `success=False` path-guard denials; a file with a syntax error → READ it
   skipped, other files still audited.
8. `{"max_findings": 1}` on the multi-bad-call file → READ `truncated=True`;
   `{"func": ""}` → READ a clean error.
9. `{"op": "clear"}` → READ header reset.
10. `{"list_tabs": true}` → confirm `_update_tabs` kept a single auditor tab;
    `{"close_tab": "<id>"}` → close loop.

## Owning dept: **dev**
Rationale: it is the missing caller-compatibility gate of the coding loop,
beside `diff_review` (which flags the signature change but not its callers) —
path-guarded, stdlib-only (`ast` parse only, never executes scanned code),
tab-state, no new shared helper. Queue rank: **third in the dev queue**, behind
the pending `test_selector` (first) and `scope_guard` (second): correctness
gates establish pass/fail and scope guards which files are in the diff; this
then catches the broken-caller regression the moment a signature changes,
before `commit_message`/`git`. Distinct from `code_grep` (literal call-site
search) and `code_outline` (module importers).
