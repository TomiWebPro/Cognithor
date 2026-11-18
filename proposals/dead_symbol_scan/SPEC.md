# Proposal: `dead_symbol_scan` (dev)

Status: accepted by gate (2026-11-18) — built by dev, check PASS (`cognithor-dev-check` run #6375), merged to main by gate (2026-11-18); queued in `queues/dev.md`, checked off in `BATCH-QUEUE.md` and listed in README. See `proposals/README.md`.

## Purpose (the weakness)
The coding loop has no **dead-code detector**: agents can locate, change, gate
and test code, but never learn which code is no longer reachable, so dead
symbols accumulate and get carried forward across turns.

1. **Every existing dev app answers a different question.** `code_outline`
   maps structure, `call_site_audit` checks callers of *one known signature*,
   `test_coverage_map` joins symbols to *tests*, `change_impact` gives the blast
   radius of *one target*, `dep_guard` checks import policy and `api_diff`
   guards a public surface. None asks "which defined symbols are referenced by
   nobody anywhere in the tree?"
2. **Deleting by guesswork is dangerous.** A public-looking name with no local
   callers may be a plugin hook, a `__all__` export, a decorator target or an
   entry point. Without a risk/label column the agent either leaves dead code
   forever or removes API that downstream apps import.
3. **No resume-friendly hand-off.** Even when the agent spots an unused
   function, it re-derives the `file:line` and re-types the
   `read_from_file`/`change_impact` params on every turn (VISION.md lens #3,
   waste).

`dead_symbol_scan` is a deterministic, read-only AST **dead-symbol detector**
for the coding loop: parse path-guarded working-dir `.py` files (no execution),
build a definition table (module functions/classes + methods) and a whole-tree
reference index (loads, attribute names and string/dynamic mentions), emit
capped `dead` rows `{file, line, kind, name, qualname, refs, risk, reason}` with
a `kept` list for rooted symbols, a `safe_delete` advisory flag, and ready-to-paste
`read_from_file` / `change_impact` params for the top candidate. Stdlib `ast`/
`os`/`re`/`json`, path-guarded, tab-state, fully human-observable in the
simulator. Distinct from `test_coverage_map` (test references only),
`call_site_audit` (one signature), `code_outline` (structure), `change_impact`
(one target) and `api_diff` (two revisions). No new shared helper.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "dead_symbol_scan",
    "name": "Dead Symbol Scan",
    "description": (
        "Read-only AST dead-symbol detector for the coding loop: parse "
        "path-guarded .py files (no execution), find defined functions/classes/"
        "methods with zero whole-tree references, flag public/entry/decorated "
        "roots as kept, and emit capped rows with risk plus ready-to-paste "
        "read/impact params. Stdlib, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧹",
    "parameters": [
        {"name": "op", "type": "string", "description": "scan|list|clear (default scan). scan is stateless; list/clear inspect the last result held in the tab.", "required": False, "default": "scan", "enum": ["scan", "list", "clear"]},
        {"name": "paths", "type": "string", "description": "JSON list of working-dir-relative paths to scan (default ['apps']).", "required": False, "default": "[\"apps\"]"},
        {"name": "entry_names", "type": "string", "description": "Comma-separated extra symbol names treated as roots/live (e.g. main,execute).", "required": False, "default": "main,execute,generate_interface,setup,teardown"},
        {"name": "include_tests", "type": "boolean", "description": "Include test files in the reference universe (default true).", "required": False, "default": True},
        {"name": "string_refs", "type": "boolean", "description": "Count string literals equal to a symbol name as references (__all__/getattr; default true).", "required": False, "default": True},
        {"name": "max_files", "type": "integer", "description": "Max .py files parsed (1-500, default 200).", "required": False, "default": 200},
        {"name": "max_symbols", "type": "integer", "description": "Max dead rows emitted (1-100, default 40).", "required": False, "default": 40},
        {"name": "max_chars", "type": "integer", "description": "Per path/name/reason char cap (1-1000, default 260).", "required": False, "default": 260},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the scan completed (dead code found is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "files_scanned", "type": "integer", "description": "Files parsed successfully.", "required": False},
        {"name": "definitions", "type": "integer", "description": "Definitions found.", "required": False},
        {"name": "symbol_count", "type": "integer", "description": "Unreferenced symbols found (before the return cap).", "required": False},
        {"name": "dead", "type": "list", "description": "Capped [{file, line, kind, name, qualname, refs, risk, reason, focus_params}] rows.", "required": False},
        {"name": "kept", "type": "list", "description": "Capped [{name, reason}] rows for rooted symbols excluded from dead.", "required": False},
        {"name": "public_count", "type": "integer", "description": "Dead rows with risk=high (public/exported-looking).", "required": False},
        {"name": "safe_delete", "type": "boolean", "description": "Advisory: true only when no dead row is high risk and all have refs=0.", "required": False},
        {"name": "focus_params", "type": "dict", "description": "Ready-to-paste read_from_file params for the first capped dead row (empty when none).", "required": False},
        {"name": "impact_params", "type": "dict", "description": "Ready-to-paste change_impact params {target:<name>, path:<file>} for the top candidate.", "required": False},
        {"name": "skipped", "type": "list", "description": "Capped [{path, reason}] rows for unreadable/SyntaxError/oversize files.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when files/symbols/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed paths JSON, a path-guard denial or an invalid cap.", "required": False},
    ],
    "config_schema": [
        {"name": "include_tests", "type": "boolean", "label": "Include Tests", "description": "Count test files as references (default true).", "required": False, "default": True},
        {"name": "string_refs", "type": "boolean", "label": "String Refs", "description": "Count string-literal name mentions as references (default true).", "required": False, "default": True},
        {"name": "max_files", "type": "integer", "label": "Max Files", "description": "Maximum .py files parsed (1-500).", "required": False, "default": 200},
        {"name": "max_symbols", "type": "integer", "label": "Max Symbols", "description": "Maximum dead rows emitted (1-100).", "required": False, "default": 40},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per path/name char cap (1-1000).", "required": False, "default": 260},
    ],
}
```

## Handler plan (`handler.py`)
- Class `DeadSymbolScanHandler(AppHandler)`; imports only
   `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`,
   `path_guard`). No cross-app imports, no core edits, no shell/network/writes,
   no execution of scanned code — `ast.parse` only, like `code_outline`.
- **Path guard:** `paths` must parse to a JSON list of strings; each relative
   path is resolved under the working dir via `apps/_lib/path_guard` (the same
   rule `code_grep`/`code_outline` use). Absolute/outside paths, NUL/binary or
   oversize files and `SyntaxError` files go to `skipped` with a clean reason;
   a denied root is a clean `success=False` error.
- **Definitions:** for each parsed file, collect top-level `FunctionDef`/
   `AsyncFunctionDef`/`ClassDef` and methods inside classes, recording
   `{file, line, kind, name, qualname}`. Char-cap all strings.
- **References:** across the whole scanned universe, collect `ast.Name` nodes
   in `Load` context and `ast.Attribute.attr` loads; when `string_refs=true`,
   also count string literal values equal to a definition name (covers
   `__all__`, `getattr` and dynamic dispatch). Count by simple name (plus
   qualname where unambiguous), excluding each definition's own site.
- **Rooting (the safety layer):** a symbol is rooted (moved to `kept`, never
   listed as dead) when it is a dunder, appears in `entry_names` (default
   `main,execute,generate_interface,setup,teardown`), starts with `test_`, is
   used as a decorator, is named in a `__all__` list, is a class method whose
   class is rooted, or is an `AppHandler` subclass hook. Record the reason.
- **Risk:** `high` when the name is public (no leading `_`) and the module has
   an `__all__` export or lives in a package `__init__.py`; `medium` when public
   without `__all__`; `low` when private. `safe_delete = (public_count == 0 and
   every dead row has refs == 0)` — advisory only; this app never edits files.
- **Hand-off:** each dead row carries a `focus_params` sketch
   `{"file":<file>,"line":<line>}` for `read_from_file`; `focus_params` is the
   first row's sketch and `impact_params =
   {"target":<name>,"path":<file>,"op":"build"}` (a `change_impact` hint) for the
   top candidate. Neither app is imported.
- **State:** `op=scan` stores its capped result in this app's own tab via
   `_update_tabs` (tab-authoritative — no new #115 global); `list` re-reads it,
   `clear` resets. Harness keys trusted/injected (#107); caps via
   `ctx.get_app_config` with an in-action fallback.
- **generate_interface:** `interface.build_interface` — header
   `[dead_symbol_scan] (label)`, `Files: <n>  Defs: <d>  Dead: <k>  Public: <p>
   Safe: <yes/no>`, capped `<risk> <file>:<line> <kind> <name> (refs=<r>)` rows,
   a `Kept: <name> (<reason>)` note and a `Next: <focus_params>` hint via
   `output.truncate_lines` (~50 lines). Empty hint:
   `execute with {"paths":"[\"apps\"]"}`.
- **get_action_summary:**
   `dead_symbol_scan: files=<n> dead=<k> public=<p> safe=<yes/no>`.
- **Safety:** deterministic, stdlib only (`ast`/`os`/`re`/`json`); read-only,
   path-guarded, bounded files/symbols/chars, no execution, no writes, no
   network, no secrets. Never mutates a tab other than its own. No new shared
   helper (reuses `interface`/`output`/`path_guard`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `dead_symbol_scan`.
2. `{"open_app":"dead_symbol_scan","params":{}}` → READ header + "Not executed
   yet" hint.
3. With fixture files created via `write_to_file` (`scan_a.py` defining `used`,
   `unused`, `_helper`, `main`, and a `Widget.run` method; `scan_b.py` calling
   `used`): `{"paths":"[\"scan_a.py\",\"scan_b.py\"]"}` → READ `dead` rows for
   `unused` and `_helper` (refs=0), `used`, `main`, `Widget.run` and `test_*`
   absent, `kept` rows for rooted names, `focus_params`/`impact_params`, and
   `public_count`/`safe_delete`.
4. Paste `focus_params` into `read_from_file` and `impact_params` into
   `change_impact` → READ the definition file and the briefing (hand-off
   checks).
5. Add `__all__ = ["unused"]` to the fixture → re-scan → READ `unused` moved to
   `kept` with reason `__all__` and `risk=high` if it is still reported.
6. `{"entry_names":"main,execute,generate_interface,setup,teardown,unused"}`
   → READ `unused` in `kept`, not in `dead`.
7. `{"string_refs":false}` with a string-only mention of `_helper` → READ
   `_helper` newly appearing as dead; with `string_refs=true` it stays rooted.
8. `{"paths":"[\"/etc/passwd\"]"}` → READ a clean `success=False` path-guard
   denial; a fixture with a `SyntaxError` and a binary file → READ them in
   `skipped` while the scan still succeeds.
9. `{"paths":"not json"}` → READ a clean `success=False` error;
   `{"max_files":1}` / `{"max_symbols":1}` / `{"max_chars":20}` on a wider tree →
   READ `truncated=true` and capped rows.
10. `{"op":"list"}` → READ the last scan result held in the tab;
    `{"op":"clear"}` → header reset.
11. `{"list_tabs":true}` → confirm `_update_tabs` kept a single scan tab;
    `{"close_tab":"<id>"}` → close loop.

## Owning dept: **dev**
Rationale: it is the missing cleanup gate of the coding loop, beside
`code_outline` (structure), `call_site_audit` (one signature),
`test_coverage_map` (test references), `change_impact` (one target),
`dep_guard` (import policy) and `api_diff` (two revisions) — stdlib `ast`,
read-only, path-guarded, tab-state, no I/O, no new shared helper. Queue rank:
**first in the dev queue** — dev is fully built/idle (last build `edit_plan`)
and every existing dev app locates, authors, tests or gates *known* code, so
unreachable symbols survive indefinitely and the agent either re-derives the
same `file:line` by hand every turn or risks deleting a public/entry-point name.
This app consults nothing but the tree and hands `read_from_file`/
`change_impact` params straight back to the existing tools. Advisory risk
labels keep deletion human-inspectable in the simulator. Proposed by ideate
2026-11-18; pending gate acceptance / not built.
