# Proposal: `change_impact` (dev)

Status: accepted by gate (2026-11-18) — built by dept/dev (commit cf146fe) and merged to main by gate (2026-11-18); live in `apps/change_impact/`, queued in `queues/dev.md` and `BATCH-QUEUE.md`. See `proposals/README.md`.

## Purpose (the weakness)
The coding loop is strong at locating code and at gating a finished diff, but
it has no **before-you-edit impact briefing**:

1. **Agents edit first and chase failures later.** `code_grep`/`code_outline`
   find code, `patch_apply`/`edit_file` change it, `test_report`/
   `traceback_explain` diagnose the fallout. Nothing answers "if I change this
   symbol, who calls it, which modules import it, and which tests touch it?"
   before the edit, so agents discover the blast radius only after budget has
   been spent on a broken change.
2. **`call_site_audit` is the wrong timing and needs the answer up front.** It
   classifies callers of a function only when given the *new* signature
   (`required_pos`, `optional_pos`, `keywords`); an agent deciding whether a
   change is safe does not yet know the new signature and must hand-derive the
   current one from source every turn.
3. **The existing views are partial.** `code_outline` shows importers but not
   callers; `test_coverage_map` maps tests to public symbols but not to a
   specific change target; `dep_guard` checks import policy, not impact. A human
   stepping through the simulator sees "tests pass" but no ranked picture of
   what a planned edit would disturb.
4. **No hand-off into the gate that already exists.** Even when an agent lists
   callers mentally, the `call_site_audit` params are re-typed from scratch
   every turn (VISION.md lens #3).

`change_impact` is a read-only, deterministic **pre-edit blast-radius briefing**
for the coding loop: given a target symbol name (or module path) and a bounded
set of path-guarded `.py` files, parse them with `ast` (no execution), find the
definition and extract its current signature, then emit capped `refs`,
`importers` and `tests` rows, a `risk` verdict (`high|medium|low`), a
ready-to-paste `call_site_audit` params sketch carrying the *current* signature,
and a `read_from_file` focus hint. Stdlib `ast` + path_guard, tab-state, fully
human-observable in the simulator. Distinct from `code_outline` (structure only,
no risk or call sites), `call_site_audit` (after-the-fact, needs a supplied
signature), `test_coverage_map` (whole-tree coverage, not one target) and
`dep_guard` (policy, not impact). Read-only, no new shared helper.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "change_impact",
    "name": "Change Impact",
    "description": (
        "Read-only pre-edit blast-radius briefing for the coding loop: find a "
        "symbol's definition and current signature via AST, then emit capped "
        "callers, importers and tests, a risk verdict, a ready-to-paste "
        "call_site_audit sketch and a read_from_file focus hint. Stdlib, no execution."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "💥",
    "parameters": [
        {"name": "target", "type": "string", "description": "Function/class name (or dotted module path when kind=module).", "required": False},
        {"name": "kind", "type": "string", "description": "symbol|module (default symbol).", "required": False, "default": "symbol", "enum": ["symbol", "module"]},
        {"name": "paths", "type": "string", "description": "Comma-separated relative file/glob paths under the working root (default whole working_dir).", "required": False, "default": ""},
        {"name": "file_glob", "type": "string", "description": "Filename glob for scanned files (default *.py).", "required": False, "default": "*.py"},
        {"name": "exclude_dirs", "type": "string", "description": "Comma-separated dir names skipped while walking (default .git,__pycache__,venv).", "required": False, "default": ".git,__pycache__,venv,.venv,node_modules"},
        {"name": "include_tests", "type": "boolean", "description": "Scan test_*.py / *_test.py / tests/ files for references (default true).", "required": False, "default": True},
        {"name": "max_files", "type": "integer", "description": "Max files parsed (1-200).", "required": False, "default": 100},
        {"name": "max_refs", "type": "integer", "description": "Max caller/reference rows (1-100).", "required": False, "default": 40},
        {"name": "max_importers", "type": "integer", "description": "Max importer rows (1-100).", "required": False, "default": 30},
        {"name": "max_tests", "type": "integer", "description": "Max test reference rows (1-100).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "description": "Per snippet/sketch char cap (1-1000).", "required": False, "default": 220},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when files were parsed and the target was located (not found is a valid result).", "required": True},
        {"name": "target", "type": "string", "description": "Target as resolved.", "required": False},
        {"name": "files_parsed", "type": "integer", "description": "Files parsed.", "required": False},
        {"name": "definition", "type": "dict", "description": "{file, line, kind, signature} of the found definition (empty when not found).", "required": False},
        {"name": "ref_count", "type": "integer", "description": "Call/reference rows found (capped).", "required": False},
        {"name": "importer_count", "type": "integer", "description": "Importing modules found (capped).", "required": False},
        {"name": "test_count", "type": "integer", "description": "Test files referencing the target (capped).", "required": False},
        {"name": "risk", "type": "string", "description": "high|medium|low — blast-radius verdict.", "required": False},
        {"name": "risk_reason", "type": "string", "description": "Short human-readable reason for the risk verdict.", "required": False},
        {"name": "refs", "type": "list", "description": "Capped [{file, line, kind, snippet}] rows; kind in call|reference.", "required": False},
        {"name": "importers", "type": "list", "description": "Capped [{file, module, line}] rows for modules importing the target module.", "required": False},
        {"name": "tests", "type": "list", "description": "Capped [{file, line, name}] rows for test references.", "required": False},
        {"name": "audit_params", "type": "dict", "description": "Ready-to-paste call_site_audit params {func, required_pos, optional_pos, keywords, required_keywords, module} using the CURRENT signature (empty when not found).", "required": False},
        {"name": "focus_hint", "type": "string", "description": "Ready-to-paste read_from_file params for the definition file (empty when not found).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when files/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty target, path-guard denial or no files.", "required": False},
    ],
    "config_schema": [
        {"name": "include_tests", "type": "boolean", "label": "Include Tests", "description": "Scan test files for references (default true).", "required": False, "default": True},
        {"name": "max_files", "type": "integer", "label": "Max Files", "description": "Maximum files parsed (1-200).", "required": False, "default": 100},
        {"name": "max_refs", "type": "integer", "label": "Max Refs", "description": "Maximum caller/reference rows (1-100).", "required": False, "default": 40},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per snippet char cap (1-1000).", "required": False, "default": 220},
    ],
}
```

## Handler plan (`handler.py`)
- Class `ChangeImpactHandler(AppHandler)`; imports only
   `core.app.app_manager.AppHandler` and `apps._lib.*` (`path_guard`,
   `interface`, `output`). No cross-app imports, no core edits, no shell/network/
   writes.
- **State:** stateless like `dep_guard`/`code_outline`; the last briefing is
   echoed into this app's own tab via `_update_tabs` so a human can read it in
   context. No module-global ledger (no new #115 instance). Harness keys
   trusted/injected (#107); caps via `ctx.get_app_config` with an in-action
   fallback.
- **Input:** a non-empty `target` is required. Split `paths` on commas, trim and
   resolve each with `apps._lib.path_guard.resolve_fs_path` against the agent
   working root; a path resolving outside allowed roots is a clean
   `success=False` error (never a silent skip). Bounded glob expansion, capped
   at `max_files`; NUL/binary/oversized files and `ast.parse` `SyntaxError`s are
   skipped into an internal `issues` note (and reflected in `truncated`).
- **Definition:** for `kind=symbol`, find the first `ast.FunctionDef`/
   `ast.AsyncFunctionDef`/`ast.ClassDef` whose `name == target`; for
   `kind=module`, match the file path's dotted name to `target`. Extract a
   compact `signature`: `required_pos = len(posonlyargs + args) - len(defaults)`
   for positional params without defaults, `optional_pos = len(defaults)`,
   `keywords` = kw-only + keyword-capable arg names, `required_keywords` =
   kw-only args without defaults. `line` is 1-based.
- **References:** walk each AST; collect `ast.Call` nodes where
   `func.id == target` or `func.attr == target` as `kind=call`, and other
   `ast.Name` loads equal to `target` as `kind=reference`. Keep a char-capped
   source-line snippet. Cap at `max_refs`.
- **Importers:** for `kind=module` (or the definition file's dotted module for
   `kind=symbol`), scan `ast.Import`/`ast.ImportFrom` across the tree and emit
   capped `{file, module, line}` rows for modules that import it.
- **Tests:** when `include_tests`, also scan `test_*.py` / `*_test.py` files and
   `tests/` directories for references to the target; cap at `max_tests`.
- **Risk:** `high` when `ref_count >= 3` or `importer_count >= 2` (or both
   tests and callers exist); `medium` when any reference/importer/test exists;
   `low` when none. `risk_reason` names the counts that drove the verdict.
- **Hand-off:** `audit_params = {"func":<target>,"required_pos":<n>,
   "optional_pos":<n>,"keywords":[...],"required_keywords":[...],
   "module":<qualifier when known>}` ready for `call_site_audit` — so the agent
   can audit callers against the *current* signature before deciding a change.
   `focus_hint = {"file":<definition file>,"line":<line>}` for `read_from_file`.
   Both empty when the target is not found.
- **generate_interface:** `interface.build_interface` — header
   `[change_impact] (label)`, `Target: <target>  Risk: <risk>  Refs: <r>
   Importers: <i>  Tests: <t>`, capped `file:line <kind> snippet` rows and an
   `Audit: <audit_params>` hint via `output.truncate_lines` (~50 lines).
   Empty hint: `execute with {"target":"process_order","paths":"apps/**/*.py,core/**/*.py"}`.
- **get_action_summary:** `change_impact: target=<target> risk=<risk> refs=<r> importers=<i> tests=<t>`.
- **Safety:** AST-only, stdlib, path-guarded, read-only; no execution, shell,
   writes, network or secrets. Bounded files/rows/chars; never mutates a tab
   other than its own. No new shared helper (reuses `path_guard`/`interface`/
   `output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `change_impact`.
2. `{"open_app":"change_impact","params":{}}` → READ header + "Not executed yet"
   hint.
3. A small tree with `def process_order(a, b=1, *, verbose=False)` and two
   callers → READ `definition.signature`, `ref_count=2`, `risk=high` (or medium
   per the rule), and `audit_params` with `required_pos=1`, `optional_pos=1`,
   `keywords=['verbose']`, `required_keywords=[]`.
4. Paste `audit_params` into `call_site_audit` → READ callers classified against
   the current signature; paste `focus_hint` into `read_from_file` → READ the
   definition file (hand-off checks).
5. Add a module that imports the definition's module → READ an `importers` row;
   add a `tests/test_x.py` reference → READ a `tests` row and a higher `risk`.
6. `{"include_tests":false}` → READ `test_count=0`; change target to a symbol
   with no references → READ `risk=low`.
7. `{"kind":"module","target":"apps.order"}` → READ a module-scoped briefing.
8. Unknown `target` → READ `success=True` with empty `definition` and empty
   hand-offs; `{"target":""}` → READ a clean `success=False` error.
9. `{"paths":"/etc/passwd"}` → READ a clean path-guard denial; a file with a
   `SyntaxError` → READ it skipped without aborting the scan.
10. `{"max_files":1}` / `{"max_refs":1}` / `{"max_chars":40}` on a larger tree →
    READ `truncated=true` and capped rows.
11. `{"list_tabs":true}` → confirm `_update_tabs` kept a single briefing tab;
    `{"close_tab":"<id>"}` → close loop.

## Owning dept: **dev**
Rationale: it is the missing pre-edit gate of the coding loop, beside
`code_outline` (structure, no impact), `call_site_audit` (needs a supplied new
signature), `test_coverage_map` (whole-tree coverage) and `dep_guard` (policy,
not impact) — stdlib AST, path-guarded, tab-state, no new shared helper. Queue
rank: **first in the dev queue**. Dev is fully built/idle (last build
`dep_guard`, 2026-11-18); every existing dev app locates, authors, tests or
gates a finished change, so agents still plan edits blind and discover callers,
importers and tests only after a failure. Distinct from `call_site_audit`
(after-the-fact, signature required) and `code_outline` (no risk or call sites).
