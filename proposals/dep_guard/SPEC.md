# Proposal: `dep_guard` (dev)

Status: accepted by gate (2026-11-18) — built by dept/dev (commit 8aac5e3) and merged to main by gate (2026-11-18); live in `apps/dep_guard/`, queued in `queues/dev.md` and `BATCH-QUEUE.md`. See `proposals/README.md`.

## Purpose (the weakness)
Cognithor's one binding rule is **extension-only growth**: "An app = 
`apps/<app_id>/` with `manifest.py` + `handler.py`. Apps import only
`core.app.app_manager.AppHandler` + `apps._lib.*`, never each other"
(COORDINATION.md). Today that rule is enforced by review, not by any tool:

1. **Forbidden imports are invisible until they bite.** Nothing stops
   `apps/foo/handler.py` from `import apps.bar` or
   `from core.app import app_manager` internals. `code_outline` shows imports
   and importers but does not judge them; `call_site_audit` checks callers of
   one signature; `api_diff` detects source API changes; `scope_guard` checks
   whether files are in a diff. None asks "is this import even legal under the
   architecture?" A single cross-app import couples two departments and breaks
   the single-writer model, and the coding loop ships it cleanly.
2. **Import cycles pass every other gate.** Two apps importing each other (or a
   helper cycle) produces a runtime failure that `test_report`/`traceback_explain`
   only catch much later, after budget has been spent. No app detects cycles
   statically across the tree.
3. **No human-inspectable architecture picture.** A human stepping through the
   loop sees "tests pass" but not "app A still imports app B," so they cannot
   steer the agent back to extension-only before the gate merges it.

`dep_guard` is a read-only, deterministic **import-policy + cycle guard** for the
coding loop: parse path-guarded `.py` files with `ast` (no execution), collect
imports, classify each against the Cognithor dependency policy (allowed:
stdlib, `core.app.app_manager`, `apps._lib.*`; violations: app→app imports,
core→apps imports, apps→core internals), detect import cycles within the scanned
module set, and emit capped `violations`/`cycles` rows, a `clean` flag and
ready-to-paste `read_from_file` focus hints. Stdlib `ast` + path_guard, tab-state,
fully human-observable in the simulator. Distinct from `code_outline` (structure
only, no policy), `call_site_audit` (callers of one signature), `api_diff`
(two revisions of a public surface) and `scope_guard` (diff file membership).
Read-only, no new shared helper.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "dep_guard",
    "name": "Dep Guard",
    "description": (
        "Read-only AST import-policy and cycle guard for the coding loop: "
        "classify imports under the extension-only rule (stdlib + "
        "core.app.app_manager + apps._lib allowed; app-to-app, core-to-apps "
        "and apps-to-core-internals flagged), detect import cycles, emit "
        "violations/cycles with read_from_file focus hints. Stdlib, no execution."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🛡️",
    "parameters": [
        {"name": "paths", "type": "string", "description": "Comma-separated path/glob list of .py files under the working root (default '*.py,apps/**/*.py,core/**/*.py').", "required": False, "default": "*.py,apps/**/*.py,core/**/*.py"},
        {"name": "app_roots", "type": "string", "description": "Comma-separated module prefixes that are apps (default 'apps').", "required": False, "default": "apps"},
        {"name": "allow_imports", "type": "string", "description": "Comma-separated extra allowed module prefixes (default 'core.app.app_manager,apps._lib').", "required": False, "default": "core.app.app_manager,apps._lib"},
        {"name": "include_stdlib", "type": "boolean", "description": "Include stdlib/third-party imports in the scanned import count (default false).", "required": False, "default": False},
        {"name": "max_files", "type": "integer", "description": "Max files parsed (1-300).", "required": False, "default": 120},
        {"name": "max_imports", "type": "integer", "description": "Max imports retained (1-1000).", "required": False, "default": 400},
        {"name": "max_violations", "type": "integer", "description": "Max violation rows emitted (1-100).", "required": False, "default": 30},
        {"name": "max_cycles", "type": "integer", "description": "Max cycle rows emitted (1-50).", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "description": "Per reason/hint char cap (1-1000).", "required": False, "default": 200},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when files were parsed (findings are a valid result).", "required": True},
        {"name": "files_parsed", "type": "integer", "description": "Files successfully parsed.", "required": False},
        {"name": "import_count", "type": "integer", "description": "Imports counted (filtered by include_stdlib).", "required": False},
        {"name": "violation_count", "type": "integer", "description": "Policy violations found.", "required": False},
        {"name": "cycle_count", "type": "integer", "description": "Import cycles found within the scanned set.", "required": False},
        {"name": "clean", "type": "boolean", "description": "True when no violations and no cycles.", "required": False},
        {"name": "violations", "type": "list", "description": "Capped [{file, line, module, rule, reason}] rows; rule in app_to_app|core_to_apps|apps_core_internal.", "required": False},
        {"name": "cycles", "type": "list", "description": "Capped [{modules, edge_count, reason}] rows for detected cycles.", "required": False},
        {"name": "issues", "type": "list", "description": "Capped [{file, reason}] rows (syntax errors, skipped binaries, path denials).", "required": False},
        {"name": "focus_hint", "type": "string", "description": "Ready-to-paste read_from_file params for the top violation/cycle (empty when clean).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when files/imports/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on no files, bad globs or path-guard denial.", "required": False},
    ],
    "config_schema": [
        {"name": "app_roots", "type": "string", "label": "App Roots", "description": "Module prefixes that are apps (default 'apps').", "required": False, "default": "apps"},
        {"name": "allow_imports", "type": "string", "label": "Allowed Imports", "description": "Extra allowed module prefixes.", "required": False, "default": "core.app.app_manager,apps._lib"},
        {"name": "max_files", "type": "integer", "label": "Max Files", "description": "Maximum files parsed (1-300).", "required": False, "default": 120},
        {"name": "max_violations", "type": "integer", "label": "Max Violations", "description": "Maximum violation rows (1-100).", "required": False, "default": 30},
    ],
}
```

## Handler plan (`handler.py`)
- Class `DepGuardHandler(AppHandler)`; imports only
   `core.app.app_manager.AppHandler` and `apps._lib.*` (`path_guard`,
   `interface`, `output`). No cross-app imports, no core edits, no shell/network/
   writes.
- **Stateless:** a pure function of the guarded files, like `plan_validate`/
   `test_coverage_map`; the result is echoed into this app's own tab via
   `_update_tabs` so a human can read the architecture picture in context. No
   module-global ledger (no new #115 instance). Harness keys trusted/injected
   (#107); caps via `ctx.get_app_config` with an in-action fallback.
- **Input:** split `paths` on commas, trim, resolve each with
   `apps._lib.path_guard.resolve_fs_path` against the agent working root; a path
   resolving outside allowed roots is a clean `success=False` error (never a
   silent skip). Glob expansion is bounded and capped at `max_files`;
   NUL/binary/oversized files are skipped into `issues`. `ast.parse` each file;
   a `SyntaxError` is recorded in `issues` and parsing continues.
- **Imports:** from each AST collect `ast.Import` names and `ast.ImportFrom`
   (`module` + level, skipping relative-level imports above 0 into `issues` as
   `relative_import_skipped`). Cap at `max_imports`. Derive the importing
   module's dotted name from its path relative to the working root (strip
   `.py`, `/`→`.`, drop trailing `__init__`).
- **Policy classification:** for each import module `m`:
   - allow when `m` is stdlib (top-level module in `sys.stdlib_module_names`,
     only counted when `include_stdlib`), or `m` equals/starts with any
     `allow_imports` prefix.
   - `app_to_app` when the importing module is under an `app_roots` prefix and
     `m` is under `apps.` but not allowed.
   - `core_to_apps` when the importing module is under `core.` and `m` is under
     an `app_roots` prefix.
   - `apps_core_internal` when the importing module is under `apps.` and `m` is
     under `core.` but not exactly `core.app.app_manager`.
   Emit capped `violations` rows `{file, line, module, rule, reason}`.
- **Cycles:** build a bounded graph of in-scope edges `importer_module →
   imported_module` (only when both are within the scanned set / app+core
   prefixes). Detect cycles with an iterative DFS + capped recursion depth,
   dedupe by normalized member tuple, cap at `max_cycles`. `clean = (violations
   == [] and cycles == [])`.
- **Hand-off:** `focus_hint = {"file": "<file>", "line": <line>}` pointing
   `read_from_file` at the first violation's file (or the first cycle member's
   file when there are no violations), empty when `clean`.
- **generate_interface:** `interface.build_interface` — header
   `[dep_guard] (label)`, `Files: <n>  Imports: <i>  Violations: <v>  Cycles: <c>
   Clean: <y/n>`, capped `file:line module -> rule` rows, capped `cycle: a -> b
   -> a` rows, and a `Focus: <focus_hint>` hint via `output.truncate_lines`
   (~50 lines). Empty hint: `execute with {"paths":"*.py,apps/**/*.py,core/**/*.py"}`.
- **get_action_summary:** `dep_guard: violations=<v> cycles=<c> clean=<y/n> files=<n>`.
- **Safety:** AST-only, stdlib, path-guarded, read-only; no execution, no shell,
   no writes, no network, no secrets. Bounded files/imports/rows/chars and DFS
   depth; never mutates a tab other than its own. No new shared helper (reuses
   `path_guard`/`interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `dep_guard`.
2. `{"open_app": "dep_guard", "params": {}}` → READ header + "Not executed yet"
   hint.
3. A clean tree (stdlib + `core.app.app_manager` + `apps._lib.*` imports only) →
   READ `violation_count=0`, `cycle_count=0`, `clean=true`, empty `focus_hint`.
4. Add `apps/foo/handler.py` with `import apps.bar` → READ a `violations` row
   with `rule=app_to_app`, `clean=false`, `focus_hint` pointing at that file.
5. Add a `core` file importing `apps.foo` → READ a `core_to_apps` row; add an
   `apps` file importing `core.agent.runner` → READ an `apps_core_internal` row
   (while `core.app.app_manager` stays allowed).
6. Two modules importing each other → READ a `cycles` row listing both modules
   and a `Focus` hint; remove one edge → READ the cycle disappear.
7. Paste `focus_hint` into `read_from_file` → READ the offending file focused
   (hand-off check).
8. A file with a `SyntaxError` → READ an `issues` row while other files parse;
   `{"paths":"/etc/passwd"}` → READ a clean `success=False` path-guard error.
9. `{"include_stdlib":true}` → READ a higher `import_count` but no new
   violations; relative imports → READ an `issues` row.
10. `{"max_files":1}` / `{"max_imports":2}` / `{"max_violations":1}` /
    `{"max_cycles":1}` on a larger tree → READ `truncated=True` and capped rows.
11. `{"list_tabs":true}` → confirm `_update_tabs` kept a single guard tab;
    `{"close_tab":"<id>"}` → close loop.

## Owning dept: **dev**
Rationale: it is the missing architecture-gate of the coding loop, beside
`code_outline` (AST structure, no policy), `api_diff` (public API changes),
`scope_guard` (diff membership) and `test_report` (results) — stdlib AST,
path-guarded, tab-state, no new shared helper. Queue rank: **first in the dev
queue**. Dev is fully built/idle (last build `test_coverage_map`, 2026-11-18);
every existing dev app locates code, authors/tests or gates a diff, but none
checks the extension-only import rule that is the project's binding constraint,
so a forbidden cross-app import or cycle still passes the whole loop. Distinct
from `code_outline` (no policy judgment) and `api_diff` (two revisions, not an
architecture invariant).
