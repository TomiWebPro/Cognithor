# Proposal: `code_grep` (dev)

Status: accepted by gate (2026-11-17) — built by dept/dev and merged to main by gate (2026-11-17); live in `apps/code_grep/`. See `proposals/README.md`.

## Purpose (the weakness)
The coding loop is `list_directory` → `file_search` → `read_from_file` →
`edit_file`/`write_to_file` → `text_diff` → `terminal`/`python_sandbox`. The
**locate-by-content** step is missing: `file_search` matches file *names* only,
`terminal` has no `grep` in its allowlist, and `git grep` needs a repo plus a
shell. So to find where a symbol, error string, or call site lives, the agent
must open and read whole files one by one — burning turns and context tokens,
and often missing the right file entirely.

`code_grep` is a bounded, read-only **content search** over files under the
agent's allowed roots: literal or regex match, optional filename glob, capped
files/matches/lines/bytes, results as `path:line:text`. It is the stdlib-only
(`os.walk` + `re`) companion to `file_search`: names vs. contents. No shell, no
writes, no network, no secrets.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "code_grep",
    "name": "Code Grep",
    "description": "Bounded literal/regex content search across working-dir files (path-guarded): find symbols, strings and call sites by file:line.",
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🔍",
    "parameters": [
        {"name": "query", "type": "string", "description": "Literal text or regex pattern to find.", "required": False, "default": ""},
        {"name": "regex", "type": "boolean", "description": "Treat query as a regex (else literal substring).", "required": False, "default": False},
        {"name": "case_sensitive", "type": "boolean", "description": "Case-sensitive matching (default false).", "required": False, "default": False},
        {"name": "path", "type": "string", "description": "Root to search, resolved through the path guard (default working_dir).", "required": False, "default": ""},
        {"name": "file_glob", "type": "string", "description": "Optional filename glob, e.g. '*.py' or '*.{py,js}'.", "required": False, "default": ""},
        {"name": "max_files", "type": "integer", "description": "Max files scanned (cap 300).", "required": False, "default": 100},
        {"name": "max_matches", "type": "integer", "description": "Max matches returned (cap 200).", "required": False, "default": 60},
        {"name": "context_lines", "type": "integer", "description": "Lines of context per match (0-3).", "required": False, "default": 0},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a search was run.", "required": True},
        {"name": "matches", "type": "list", "description": "Capped [{path, line, text}] match rows.", "required": False},
        {"name": "match_count", "type": "integer", "description": "Matches found before the return cap.", "required": False},
        {"name": "files_scanned", "type": "integer", "description": "Number of files actually scanned.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "Whether files, matches or per-file bytes were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error for empty query, bad regex or path-guard denial.", "required": False},
    ],
    "config_schema": [
        {"name": "working_dir", "type": "string", "label": "Working Directory", "description": "Default search root; relative paths resolve against it.", "required": False, "default": "."},
        {"name": "allowed_roots", "type": "string", "label": "Allowed Roots", "description": "Comma-separated roots the search tree must stay inside (workspace + temp by default).", "required": False, "default": ""},
        {"name": "exclude_dirs", "type": "string", "label": "Excluded Directories", "description": "Comma-separated directory names to prune (defaults include .git, __pycache__, node_modules, .venv).", "required": False, "default": ""},
    ],
}
```

## Handler plan (`handler.py`)
- Class `CodeGrepHandler(AppHandler)`; imports only `core.app.app_manager.AppHandler`
  and `apps._lib.*` (`interface`, `output`, `path_guard`). No cross-app imports,
  no core edits.
- **Root:** resolve `path` (or config `working_dir`) with
  `path_guard.resolve_fs_path(..., app_config=_app_config, expect="dir", must_exist=True)`.
  A denied/outside path returns a clean `path_guard.path_error_result` result.
  The resolved real path is the only tree walked; symlinks that escape are
  rejected by the guard.
- **Walk:** `os.walk(root)` (top-down), prune excluded dir names (config
  `exclude_dirs` plus built-in `.git`, `__pycache__`, `node_modules`, `.venv`,
  `.pytest_cache`, `__pypackages__`), apply `file_glob` via `fnmatch` to each
  filename. Cap `files_scanned` at `max_files` (clamped 1-300) and stop walking
  once reached; set `truncated`.
- **Per file:** skip files over a byte cap (e.g. 512k) and files containing a
  NUL byte in the first 8k (binary); cap total bytes read. Read as text with
  `errors="replace"`; cap per-line displayed text via
  `output.truncate_text(max_chars=200)`.
- **Match:** compile once — `re.compile(re.escape(query), flags)` for literal,
  else validate pattern length (e.g. <= 500 chars) and `re.compile(query, flags)`;
  bad regex → `success=False, error`. `flags = re.IGNORECASE` unless
  `case_sensitive`. For each matching line record
  `{path: relpath, line: 1-based, text: capped}`; optional `context_lines`
  (0-3) adds neighbouring lines prefixed ` ` into `text`. Stop at `max_matches`
  (clamped 1-200), record pre-cap `match_count`, set `truncated`.
- **Result:** return `success/matches/match_count/files_scanned/truncated` plus
  `past_action_summary` (`code_grep: '<query>' -> N matches in M files`). When
  `_tab_label`/`tab_label` is present, return `_update_tabs` rewriting this
  app's own tab with the stored result (same pattern as `text_diff`/`fetch_url`).
- **generate_interface:** `interface.build_interface` — header `[code_grep]
  (label)`, query + glob + case/regex flags + `N matches / M files`, then a
  numbered `path:line: text` preview via `output.truncate_lines(max_lines~40)`.
  Empty hint: `execute with {"query": "TODO"}`.
- **get_action_summary:** `code_grep: <query> -> N matches (truncated?)`.
- **Safety:** read-only, all filesystem access goes through `path_guard` roots;
  no shell, no network, no writes, no secrets; bounded files/matches/bytes/lines.

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `code_grep`.
2. `{"open_app": "code_grep", "params": {"query": "TODO"}}` → READ context:
   header + "Not executed yet" hint.
3. `{"command": "execute", "app_id": "code_grep", "action": {"query": "AppHandler", "file_glob": "*.py", "path": "apps"}}`
   → READ: capped `path:line: text` rows, `match_count`, `files_scanned`,
   `truncated` state.
4. Execute with `{"query": "get_.*_interface", "regex": true}` → observe regex
   matches; execute with `{"regex": true, "query": "["}` → observe clean
   `success=False` bad-regex error.
5. Execute with `file_glob` restricted to one extension and with `exclude_dirs`
   → observe fewer files scanned; execute with `path` outside allowed roots →
   observe clean path-guard `success=False`.
6. Execute with tiny `max_files`/`max_matches` → observe `truncated=true` and
   capped rows.
7. `{"list_tabs": true}` → confirm `_update_tabs` kept a single grep tab;
   `{"close_tab": "<id>"}` → confirm the close loop.

## Owning dept: **dev**
Rationale: it is coding-loop tooling beside `terminal`, `python_sandbox`, `git`
and `text_diff`, and is stdlib-only with no new shared dependency. Queue rank:
**first in the dev queue** — locating code by content is the prerequisite for
targeted reads/edits/diffs; it makes every later coding-loop step cheaper.
