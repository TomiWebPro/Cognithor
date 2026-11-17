# Proposal: `text_diff` (dev)

Status: accepted by gate (2026-11-17) — built by dept/dev and merged to main by gate (2026-11-17); live in `apps/text_diff/`. See `proposals/README.md`.

## Purpose (the weakness)
The coding loop is `list_directory` → `read_from_file` → `edit_file`/`write_to_file`
→ `terminal`/`python_sandbox`. After an edit the agent has no cheap way to see
**exactly what changed** before running tests. The queued `git` app gives diffs
only inside a git repo scoped to `working_dir`; arbitrary strings and files
outside a repo are invisible.

`text_diff` is a pure stdlib (`difflib`) unified-diff generator over two text
inputs (or two files read through `apps._lib.path_guard`). It gives a compact,
truncatable change set for edit verification, version comparison, and "did my
patch apply?" checks. No shell, no writes, no network, no secrets.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "text_diff",
    "name": "Text Diff",
    "description": "Unified diff of two texts or two working-dir files (difflib); verify edits in coding loops.",
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🔀",
    "parameters": [
        {"name": "a", "type": "string", "description": "'Before' text.", "required": False},
        {"name": "b", "type": "string", "description": "'After' text.", "required": False},
        {"name": "a_path", "type": "string", "description": "Optional path to read 'before' from (working_dir scoped).", "required": False},
        {"name": "b_path", "type": "string", "description": "Optional path to read 'after' from (working_dir scoped).", "required": False},
        {"name": "a_label", "type": "string", "description": "Label for before side.", "required": False, "default": "before"},
        {"name": "b_label", "type": "string", "description": "Label for after side.", "required": False, "default": "after"},
        {"name": "context_lines", "type": "integer", "description": "Diff context lines (max 20).", "required": False, "default": 3},
        {"name": "max_lines", "type": "integer", "description": "Diff line cap (max 400).", "required": False, "default": 120},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True on a computed diff.", "required": True},
        {"name": "changed", "type": "boolean", "description": "Whether the two inputs differ.", "required": True},
        {"name": "diff", "type": "string", "description": "Unified diff text (truncated).", "required": False},
        {"name": "lines_added", "type": "integer", "description": "Count of + lines.", "required": False},
        {"name": "lines_removed", "type": "integer", "description": "Count of - lines.", "required": False},
        {"name": "hunk_count", "type": "integer", "description": "Number of @@ hunks.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "Whether the diff was capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error when inputs missing/invalid.", "required": False},
    ],
}
```

## Handler plan (`handler.py`)
- Class `TextDiffHandler(AppHandler)`; imports only `AppHandler` + `apps._lib`
  (`interface`, `output`, `path_guard`). No cross-app imports, no core edits.
- **Input resolution:** prefer `a`/`b` text; if `a_path`/`b_path` given, read via
  `apps._lib.path_guard` using the agent's `working_dir` config (path traversal
  / outside-dir reads are rejected). Cap each input at ~200k chars before diffing.
- **execute(params):** if neither side resolvable → `success=False`, `error`.
  Compute `difflib.unified_diff(a_lines, b_lines, fromfile=a_label, tofile=b_label,
  n=context_lines, lineterm="")`. Count `+`/`-` lines excluding `---`/`+++`
  headers; count `@@` hunks; `changed = (a != b)`. Cap the diff with
  `_lib.output.truncate_lines(max_lines=...)` and set `truncated`. Add
  `past_action_summary`. Support `_tab_label` → `_update_tabs` like other apps.
- **generate_interface:** `interface.build_interface` — header `[text_diff] (label)`,
  labels, `+X/-Y`, `changed`, then the diff preview via `output.truncate_lines`.
  Empty hint: `execute with {"a": "...", "b": "..."}`.
- **get_action_summary:** `text_diff: +X/-Y (changed|unchanged)`.
- **Safety:** file reads only via `path_guard` (never raw `open`), no writes,
  no shell, bounded inputs/outputs, no secrets. Pure CPU.

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → agent menu → install/enable `text_diff`.
2. `{"open_app": "text_diff", "params": {"a_label": "v1", "b_label": "v2"}}`
   → READ context: header + "Not executed yet" hint.
3. `{"command": "execute", "app_id": "text_diff", "action": {"a": "hello\nworld\n", "b": "hello\nthere\n"}}`
   → READ: unified diff shows `-world` and `+there`, `lines_added=1`,
   `lines_removed=1`, `changed=true`.
4. Execute again with `a == b` → observe `changed=false`, empty/"no changes" diff.
5. Execute with `a_path`/`b_path` pointing at two small files under `working_dir`
   → READ the diff; then try a path outside `working_dir` → observe a clean
   `success=False` path-guard error.
6. Oversized input → observe `truncated=true` and capped diff lines.
7. `{"list_tabs": true}` → confirm `_update_tabs` kept one tab; `{"close_tab": "<id>"}` → close loop.

## Owning dept: **dev**
Rationale: coding-loop tooling beside `terminal`, `python_sandbox`, and `git`.
`git` covers repo-scoped diffs; `text_diff` covers arbitrary text/file diffs
without a repo and is a stdlib-only, no-permission utility. Queue rank:
**after `git`, before `python_sandbox`** — the edit-verify step sits between
making the change and running it.
