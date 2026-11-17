# Proposal: `patch_apply` (fs)

Status: accepted by gate (2026-11-17) — built by dept/fs and merged to main by gate (2026-11-17); live in `apps/patch_apply/`. See `proposals/README.md`.

## Purpose (the weakness)
The coding loop can now **produce** and **review** diffs: `code_grep`/
`code_outline` locate code, `read_from_file` shows it, `edit_file` changes it and
`text_diff` renders a unified diff for verification. But there is no way to
**apply a reviewed diff back to files**. `edit_file` only does literal string
replacement and `write_to_file` only rewrites a whole file, so a multi-hunk
unified diff (the natural output of `text_diff`, `git diff`, or an LLM's patch)
cannot be applied without the agent manually replaying each hunk — error-prone,
context-hungry, and easy to get a line number wrong.

`patch_apply` closes the `diff → review → apply → verify` chain. It parses a
unified diff, maps `a/`/`b/` paths under the agent's working dir through the
shared path guard, matches each hunk's context lines against the target file,
and either previews the result (dry-run, the default) or writes it behind an
explicit confirm gate. It is bounded (files/hunks/lines/bytes), atomic (no
writes if any hunk fails), path-guarded, and uses only stdlib + existing
`apps/_lib` helpers — no shell, no network, no code execution.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "patch_apply",
    "name": "Patch Apply",
    "description": (
        "Apply a reviewed unified diff (e.g. text_diff/git diff output) back to "
        "path-guarded working-dir files: parse a/b hunks, match context, "
        "dry-run by default, confirm gate + caps for real writes, re-diff hint "
        "for verification. No shell, no network, no code execution."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🩹",
    "parameters": [
        {"name": "diff", "type": "string", "description": "Unified diff text to apply (from text_diff/git diff).", "required": False, "default": ""},
        {"name": "dry_run", "type": "boolean", "description": "Preview hunks without writing (default true).", "required": False, "default": True},
        {"name": "confirm", "type": "boolean", "description": "Must be true to perform real writes.", "required": False, "default": False},
        {"name": "working_dir", "type": "string", "description": "Base dir for a/b paths (falls back to config working_dir, then '.').", "required": False, "default": ""},
        {"name": "strip_prefix", "type": "integer", "description": "Path components to strip from diff a/b headers (default 1).", "required": False, "default": 1},
        {"name": "max_files", "type": "integer", "description": "Max files touched (cap 20).", "required": False, "default": 5},
        {"name": "max_hunks", "type": "integer", "description": "Max hunks per run (cap 100).", "required": False, "default": 40},
        {"name": "max_file_bytes", "type": "integer", "description": "Skip files larger than this (cap 512000).", "required": False, "default": 200000},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the patch parsed and all hunks matched (dry-run counts).", "required": True},
        {"name": "dry_run", "type": "boolean", "description": "Whether this was a preview (no writes).", "required": False},
        {"name": "would_apply", "type": "boolean", "description": "True when dry_run found a clean, applicable patch.", "required": False},
        {"name": "changed", "type": "list", "description": "Capped [{path, hunks, lines_added, lines_removed}] per file.", "required": False},
        {"name": "hunks_applied", "type": "integer", "description": "Hunks matched/applied.", "required": False},
        {"name": "hunks_failed", "type": "integer", "description": "Hunks that failed context matching.", "required": False},
        {"name": "failed_files", "type": "list", "description": "Paths whose hunks failed or were blocked.", "required": False},
        {"name": "written", "type": "boolean", "description": "True only when real writes were performed.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "Whether files/hunks/bytes were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on invalid diff, path-guard denial or missing confirm.", "required": False},
    ],
    "config_schema": [
        {"name": "working_dir", "type": "string", "label": "Working Directory", "description": "Default base dir for relative diff paths.", "required": False, "default": "."},
        {"name": "allowed_roots", "type": "string", "label": "Allowed Roots", "description": "Comma-separated roots paths must stay inside (workspace + temp by default).", "required": False, "default": ""},
    ],
    "requires_confirmation": True,
}
```

## Handler plan (`handler.py`)
- Class `PatchApplyHandler(AppHandler)`; imports only `AppHandler` and
  `apps._lib.*` (`interface`, `output`, `path_guard`). No cross-app imports, no
  core edits, no new shared helper.
- **Parse diff:** split `diff` into per-file sections on `--- a/path` /
  `+++ b/path` headers (handle `--- /dev/null` for new files) and `@@ -l,c
  +l,c @@` hunk headers; collect each hunk's context (` `), removed (`-`) and
  added (`+`) lines. Reject malformed diffs with a clean `success=False, error`.
  Cap `max_files`/`max_hunks`; set `truncated`.
- **Resolve paths:** for each file, strip `strip_prefix` leading components from
  the `b/` path, join to `working_dir`/config, and call
  `path_guard.resolve_fs_path(..., app_config=_app_config, expect="file",
  must_exist=...)`. New files (`/dev/null` before side) use
  `allow_missing_leaf=True`; denied/outside paths return a
  `path_guard.path_error_result`-style error and abort all writes.
- **Match + apply:** read target bytes (skip NUL/binary, cap `max_file_bytes`),
  split lines; for each hunk, seek the context window from the declared line,
  falling back to a full-file scan for a unique match; build the new line list
  from context + `+`/`-` lines. A hunk with no unique match is a failure. All
  hunks across all files must match before any write (atomic run).
- **Write:** `dry_run=true` (default) → no writes, report `would_apply=true` and
  the `changed` summary. Real writes require `dry_run=false` **and**
  `confirm=true`; otherwise return a blocked error with `written=false`. On a
  confirmed apply, write each file and report `written=true`. All reads/writes
  go through the path guard; no shell, no `subprocess`, no exec.
- **Result tab:** store the summary via `_update_tabs` under this app's tab
  label so it survives the per-turn rebuild. Include a `verify_hint` telling the
  agent to re-run `text_diff` on the same inputs.
- **generate_interface:** `interface.build_interface` — header
  `[patch_apply] (label)`, mode (`dry-run`/`apply`) + `would_apply`/`written`,
  `hunks_applied/hunks_failed`, a capped per-file `path (+A/-R, H hunks)` preview
  via `output.truncate_lines`, plus failure lines. Empty hint:
  `execute with {"diff": "<unified diff>", "dry_run": true}`.
- **get_action_summary:** `patch_apply: <dry-run|apply> -> N files, A hunks applied, F failed`.
- **Safety:** path-guarded, confirm-gated, dry-run default, atomic, bounded
  files/hunks/bytes, no shell/network/code execution/secrets. Reuses existing
  `path_guard`/`interface`/`output` — no new shared helper needed.

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `patch_apply`.
2. Seed a working-dir file (e.g. `data/patch_me.txt`) via `write_to_file`.
3. `{"open_app": "patch_apply", "params": {}}` → READ context: header +
   "Not executed yet" hint.
4. Produce a diff with `text_diff` (or supply an inline unified diff changing one
   line), then `{"command": "execute", "app_id": "patch_apply", "action": {"diff": "<diff>", "dry_run": true}}`
   → READ `dry-run`, `would_apply=true`, per-file preview; `read_from_file` shows
   the file is **unchanged**.
5. `{"diff": "...", "dry_run": false, "confirm": false}` → READ blocked by
   confirm gate, `written=false`; `read_from_file` still unchanged.
6. `{"diff": "...", "dry_run": false, "confirm": true}` → READ `written=true`,
   `hunks_applied`, per-file summary; `read_from_file` shows the new content.
7. `text_diff` re-verify (before vs after) → READ `changed=false` for the
   verified pair; a stale/context-mismatched diff → READ clean `hunks_failed`
   error with no writes; a `b//etc/...` header → READ path-guard denial.
8. `{"list_tabs": true}` → confirm `_update_tabs` kept a single tab;
   `{"close_tab": "<id>"}` → close loop.

## Owning dept: **fs**
Rationale: it mutates working-dir files exclusively through the shared path
guard — the same family as `edit_file`/`write_to_file` — and is stdlib-only with
no new shared dependency. Queue rank: **first in the fs queue** — fs has all 7
owned apps built and no proposal assigned, and this is the missing apply step of
the coding loop (diff review without apply is a dead end); it gives the idle fs
builder a concrete, high-leverage app. No `_lib` change required.
