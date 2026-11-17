# Proposal: `code_outline` (dev)

Status: accepted by gate (2026-11-17) — built by dept/dev and merged to main by gate (2026-11-17); live in `apps/code_outline/`. See `proposals/README.md`.

## Purpose (the weakness)
The coding loop is `list_directory` → `file_search` → `code_grep` →
`read_from_file` → `edit_file` → `text_diff` → `terminal`/`python_sandbox`.
Two navigation gaps remain:

1. **No structural map of a file.** `code_grep` (pending) finds *where* a
   symbol appears, and `read_from_file` dumps raw text, but neither tells the
   agent what functions/classes/methods a file contains, their signatures, or
   their line numbers. To edit one method in a 1000-line file the agent reads
   the whole file (wasting context every turn) or guesses line ranges.
2. **No dependency view.** `file_search` matches names only; there is no way
   to ask "what does this file import?" or "which files import this module?"
   without grepping for import lines and manually filtering comments/strings.
   That makes impact analysis of a refactor guesswork.

`code_outline` is a bounded, read-only **structural outline** of source files
under the agent's allowed roots. It uses Python's `ast` (stdlib, no execution,
no shell), plus a text-based import scan for non-Python files, to emit:

- a symbol outline (`file:line: kind name(signature)`) for classes/functions/
  methods, and
- a dependency view (imports of a file, or a capped reverse-import index).

It is the stdlib-only structural companion to `code_grep`: `code_grep` = by
content, `code_outline` = by structure. No writes, no network, no secrets, no
code execution.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "code_outline",
    "name": "Code Outline",
    "description": "Bounded, read-only structural outline of source files (AST symbols + imports/reverse imports, path-guarded): map code by structure, not raw text.",
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🗺️",
    "parameters": [
        {"name": "mode", "type": "string", "description": "outline|imports|importers (default outline).", "required": False, "default": "outline", "enum": ["outline", "imports", "importers"]},
        {"name": "path", "type": "string", "description": "File for outline/imports, or dir root for importers; resolved through the path guard (default working_dir).", "required": False, "default": ""},
        {"name": "max_files", "type": "integer", "description": "Max files scanned for importers (cap 300).", "required": False, "default": 100},
        {"name": "max_symbols", "type": "integer", "description": "Max symbol rows returned (cap 200).", "required": False, "default": 60},
        {"name": "max_imports", "type": "integer", "description": "Max import rows returned (cap 200).", "required": False, "default": 60},
        {"name": "max_file_bytes", "type": "integer", "description": "Skip files larger than this (cap 512000).", "required": False, "default": 200000},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when an outline/import scan was produced.", "required": True},
        {"name": "mode", "type": "string", "description": "Mode run.", "required": False},
        {"name": "symbols", "type": "list", "description": "Capped [{file, line, kind, name, signature}] outline rows.", "required": False},
        {"name": "imports", "type": "list", "description": "Capped [{module, names}] rows for mode=imports.", "required": False},
        {"name": "importers", "type": "list", "description": "Capped [{file, line}] rows that import the target, for mode=importers.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "Whether files/symbols/imports were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error for missing path, syntax error or path-guard denial.", "required": False},
    ],
    "config_schema": [
        {"name": "working_dir", "type": "string", "label": "Working Directory", "description": "Default path root; relative paths resolve against it.", "required": False, "default": "."},
        {"name": "allowed_roots", "type": "string", "label": "Allowed Roots", "description": "Comma-separated roots the path must stay inside (workspace + temp by default).", "required": False, "default": ""},
        {"name": "exclude_dirs", "type": "string", "label": "Excluded Directories", "description": "Comma-separated directory names to prune (defaults include .git, __pycache__, node_modules, .venv).", "required": False, "default": ""},
    ],
}
```

## Handler plan (`handler.py`)
- Class `CodeOutlineHandler(AppHandler)`; imports only `AppHandler` and
  `apps._lib.*` (`interface`, `output`, `path_guard`). No cross-app imports, no
  core edits. Depends on the already-accepted `code_grep` spec's path-guard
  usage pattern, but imports no other app.
- **Root:** resolve `path` (or config `working_dir`) with
  `path_guard.resolve_fs_path(..., app_config=_app_config,
  expect="file"/"dir", must_exist=True)` per mode. Denied/outside paths return
  a clean `path_guard.path_error_result` result.
- **mode=outline / mode=imports (single file):**
  - Read bytes up to `max_file_bytes` (clamped ≤512000); skip NUL/binary.
  - For `.py`: `ast.parse(source)` (no execution). Walk the tree and emit rows
    for `ClassDef`, `FunctionDef`, `AsyncFunctionDef` (and nested methods with
    a dotted `Class.method` name); `line` = 1-based `node.lineno`, `kind` =
    `class`/`func`/`method`, `signature` = argument names + annotations
    rendered compactly via `output.truncate_text(max_chars~120)`.
  - For `mode=imports`: collect `ast.Import` / `ast.ImportFrom` into
    `{module, names}` rows (deduped). For non-Python files, fall back to a
    line-based text scan of `import`/`from ... import` lines (no execution).
  - `SyntaxError` (or unreadable file) → `success=False, error`, no partial
    rows. Cap rows at `max_symbols` / `max_imports`; set `truncated`.
- **mode=importers (dir root):** `os.walk(root)` top-down, prune excluded dirs
  (config + built-ins), apply a `.py` file glob, cap `files_scanned` at
  `max_files`. For each file parse imports via the AST path above and emit a
  `{file: relpath, line}` row when the target basename matches an imported
  module. Dedupe, cap at `max_imports`, set `truncated`.
- **Result:** return `success/mode/symbols|imports|importers/truncated` plus
  `past_action_summary` (`code_outline: <mode> <path> -> N rows`). When
  `_tab_label`/`tab_label` present, return `_update_tabs` rewriting this app's
  own tab with the stored result (same pattern as `code_grep`/`text_diff`).
- **generate_interface:** `interface.build_interface` — header
  `[code_outline] (label)`, mode + path + `N rows`, then a numbered
  `file:line: kind name(signature)` / import preview via
  `output.truncate_lines` (cap ~40 lines). Empty hint:
  `execute with {"mode": "outline", "path": "apps/foo/handler.py"}`.
- **get_action_summary:** `code_outline: <mode> <path> -> N rows (truncated?)`.
- **Safety:** read-only, no code execution (`ast.parse` only), no shell,
  no network, no writes, no secrets; all filesystem access through `path_guard`
  roots; bounded files/symbols/imports/bytes/lines.

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `code_outline`.
2. `{"open_app": "code_outline", "params": {"mode": "outline", "path": "apps/workflow/handler.py"}}`
   → READ context: header + "Not executed yet" hint.
3. `{"command": "execute", "app_id": "code_outline", "action": {"mode": "outline", "path": "apps/workflow/handler.py"}}`
   → READ: capped `file:line: class/func/method name(signature)` rows with
   line numbers and classes/methods present.
4. `{"mode": "imports", "path": "apps/workflow/handler.py"}` → READ:
   deduped `{module, names}` rows (stdlib `json`, `ast`, etc.).
5. `{"mode": "importers", "path": "apps", "max_files": 40}` → READ:
   capped `{file, line}` rows listing files that import the target.
6. `{"mode": "outline", "path": "apps/workflow/handler.py", "max_symbols": 2}`
   → READ `truncated=true` and 2 rows; execute with a syntax-error file or a
   path outside allowed roots → READ clean `success=False` error.
7. `{"list_tabs": true}` → confirm `_update_tabs` kept a single outline tab;
   `{"close_tab": "<id>"}` → close loop.

## Owning dept: **dev**
Rationale: it is coding-loop navigation tooling beside `code_grep`,
`file_search` and `text_diff`, is stdlib-only (`ast` + `os.walk` +
`path_guard`), and needs no new shared helper. Queue rank: **first in the dev
queue** — `code_grep` locates code by text; `code_outline` maps it by structure
so targeted reads/edits no longer require dumping whole files.
