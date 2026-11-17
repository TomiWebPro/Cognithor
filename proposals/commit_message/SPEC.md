# Proposal: `commit_message` (dev)

Status: proposed by ideate (2026-11-17) — ranked fourth in `queues/dev.md`
(after the pending `test_report`→built, `traceback_explain`→built and
`secret_scan`); pending gate acceptance + build. See `proposals/README.md`.

## Purpose (the weakness)
The coding loop is `list_directory` → `code_grep`/`code_outline` →
`read_from_file` → `edit_file`/`patch_apply` → `text_diff` →
`terminal`/`python_sandbox` → `test_report` → `traceback_explain` →
`secret_scan` → `git`. Its last step is the weakest: `git` needs a commit
message, but nothing in the loop turns "what changed" into a clean, reviewable
message. `text_diff`/`git diff` produce a raw diff and `test_report`/`secret_scan`
produce correctness/safety flags, yet the agent still writes the message itself
each turn. Concretely, agents:

1. **Re-derive the change summary every turn** — the diff is re-read and
   re-summarised from a rebuilt context, so the subject drifts and the same
   token budget is paid repeatedly.
2. **Write vague, inconsistent messages** — "fix stuff", "updates", "wip"
   instead of a conventional `type(scope): subject` with a scoped body; the
   "why" is lost.
3. **Ignore the safety/correctness signals** — a `secret_scan.ok=false` or a
   red test does not visibly gate the message, so an unsafe change is described
   as ready to commit.

`commit_message` is a read-only, deterministic **commit-message drafter**: given
explicit `text` (a unified diff from `text_diff`/`git diff`) or a path-guarded
diff file, it extracts changed files and hunk counts, infers a conventional type
(`feat`/`fix`/`docs`/`refactor`/`test`/`chore`/…), and emits a capped
`type(scope): subject` + bullet body + footer as a **ready-to-paste** message for
`git`. An optional `secret_ok` input (from `secret_scan.ok`) forces `ready=false`
and a review footer when the change is unsafe. It does **not** run git or commit
anything — pure stdlib parsing, path-guarded, bounded, fully human-observable in
the simulator. Distinct from `text_diff` (produces the diff, not the message)
and `git` (needs the message, does not compose it).

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "commit_message",
    "name": "Commit Message",
    "description": (
        "Read-only commit-message drafter over a unified diff: extract changed "
        "files and hunk/add/delete counts, infer a conventional-commit type and "
        "scope, and emit a capped type(scope): subject + body + footer ready to "
        "paste into git. An optional secret_ok flag gates a ready verdict. No "
        "execution, no commits."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "📝",
    "parameters": [
        {"name": "text", "type": "string", "description": "Explicit unified-diff text (takes priority over path).", "required": False},
        {"name": "path", "type": "string", "description": "Path-guarded diff file used when text is absent.", "required": False, "default": ""},
        {"name": "working_dir", "type": "string", "description": "Root for resolving relative paths (default cwd).", "required": False},
        {"name": "type_hint", "type": "string", "description": "Override inferred type.", "required": False, "default": "", "enum": ["", "feat", "fix", "docs", "refactor", "test", "chore", "perf", "build", "ci"]},
        {"name": "scope", "type": "string", "description": "Explicit scope override (else inferred from paths).", "required": False, "default": ""},
        {"name": "secret_ok", "type": "boolean", "description": "Pass secret_scan.ok; false -> ready=false + review footer (default true).", "required": False, "default": True},
        {"name": "max_diff_chars", "type": "integer", "description": "Total diff text cap (max 40000).", "required": False, "default": 8000},
        {"name": "max_files", "type": "integer", "description": "Max changed-file rows retained (max 30).", "required": False, "default": 12},
        {"name": "max_body_lines", "type": "integer", "description": "Max body bullet lines (max 30).", "required": False, "default": 10},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a diff was parsed and a message drafted.", "required": True},
        {"name": "type", "type": "string", "description": "Inferred/overridden conventional type.", "required": False},
        {"name": "scope", "type": "string", "description": "Inferred/overridden scope (may be empty).", "required": False},
        {"name": "subject", "type": "string", "description": "Capped imperative subject line.", "required": False},
        {"name": "body", "type": "list", "description": "Capped bullet lines summarising per-file changes.", "required": False},
        {"name": "footer", "type": "string", "description": "Review/empty footer; carries the safety warning when secret_ok is false.", "required": False},
        {"name": "message", "type": "string", "description": "Full capped ready-to-paste commit message.", "required": True},
        {"name": "files_changed", "type": "list", "description": "Capped [{path, added, deleted}] changed-file rows.", "required": False},
        {"name": "ready", "type": "boolean", "description": "False when secret_ok is false or no recognizable diff was found.", "required": True},
        {"name": "truncated", "type": "boolean", "description": "True when diff/files/body were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty input, unreadable/outside-root path or no diff lines.", "required": False},
    ],
    "config_schema": [
        {"name": "fs_allow_roots", "type": "string", "label": "Allowed Roots", "description": "Roots a diff-file path must stay inside (workspace + temp by default).", "required": False, "default": ""},
        {"name": "max_diff_chars", "type": "integer", "label": "Max Diff Chars", "description": "Cap on diff text parsed (max 40000).", "required": False, "default": 8000},
        {"name": "max_files", "type": "integer", "label": "Max Files", "description": "Maximum changed-file rows retained (1-30).", "required": False, "default": 12},
    ],
}
```

## Handler plan (`handler.py`)
- Class `CommitMessageHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`,
  `path_guard`). No cross-app imports, no core edits, no shell/execution,
  no network, no writes, no commits.
- **Input source (two paths):** 1) explicit `text` wins (pure offline path, e.g.
  paste `text_diff` output); 2) else resolve `path` via
  `path_guard.resolve_fs_path(..., app_config=_app_config, working_dir=...,
  expect="file", must_exist=True)`, read at most `max_diff_chars`, decode with
  replacement, reject NUL/binary; a denied path is a clean `success=False`
  error. Neither source → error with a hint to pass `text` or `path`.
- **Parsing (stdlib `re` only):** recognise `diff --git a/… b/…`, `+++ b/…`
  file headers, `@@` hunk headers and `+`/`-` line prefixes (ignore `+++`/`---`).
  Accumulate `{path, added, deleted}` per changed file (cap `max_files`, count
  hunks). If no diff/file/hunk lines are found → `success=False, error` so junk
  never looks like a valid change.
- **Type inference:** `type_hint` wins; else docs paths (`*.md`, `docs/`) →
  `docs`, test paths (`test_*.py`, `tests/`) → `test`, config/CI paths →
  `chore`/`ci`, an added `def`/`class` or "add"/"introduce" verb → `feat`,
  otherwise → `fix`. Scope inferred from the most common top-level source dir
  (or explicit `scope`); capped and sanitised.
- **Message:** `subject` = capped imperative phrase from the leading changed
  symbol or file name; `body` = capped `+N/-M path` bullet rows per changed
  file; `footer` = empty, or `Review before commit: secret_scan reported
  findings` when `secret_ok` is false. `message` =
  `type(scope): subject` + `\n\n` + body + `\n\n` + footer, capped via
  `output.truncate_text`. `ready = secret_ok and has_diff`.
  Execution result is echoed into `_update_tabs` self-tab when `_tab_label`
  is present (standard pattern).
- **generate_interface:** `interface.build_interface` — header
  `[commit_message] (label)`, `Ready: <bool>  Type: <type>(<scope>)`, the
  `message` block, capped changed-file rows and a `Verify:` hint to re-run
  `secret_scan`/`git` (cap ~35 lines via `output.truncate_lines`). Empty hint:
  `execute with {"text": "<unified diff>"}` or `{"path": "change.diff"}`.
- **get_action_summary:** `commit_message: ready=<bool> type=<type> files=N`.
- **Safety:** read-only, deterministic, stdlib only; path-guarded reads;
  bounded chars/files/body; never shells out, commits, or writes; no new shared
  helper (reuses `interface`/`output`/`path_guard`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `commit_message`.
2. `{"open_app": "commit_message", "params": {}}` → READ header + "Not executed
   yet" hint.
3. `{"command": "execute", "app_id": "commit_message", "action": {"text": "<unified diff touching src/core.py with an added function and tests/test_core.py>"}}`
   → READ `ready=true`, inferred `type`, a `type(scope): subject` subject,
   bullet body rows and the full `message` in the tab.
4. `{"type_hint": "docs", "scope": "readme"}` on a `README.md` diff → READ
   `docs(readme): …` subject (hint/scope override honoured).
5. `{"secret_ok": false}` on the same diff → READ `ready=false` and the
   `Review before commit: secret_scan reported findings` footer in `message`.
6. Execute with `{"path": "<saved .diff in workspace>"}` → READ the same drafted
   message; `{"path": "/etc/passwd"}` → READ a clean path-guard `success=false`
   error.
7. `{"max_files": 1}` on a multi-file diff → READ `truncated=true` and one
   changed-file row; empty `text` and random text → READ clean `success=false`
   errors.
8. `{"list_tabs": true}` → confirm `_update_tabs` kept a single draft tab;
   `{"close_tab": "<id>"}` → close loop.

## Owning dept: **dev**
Rationale: it is the message-drafting step at the end of dev's coding loop,
beside `text_diff`, `secret_scan`, `test_report` and `git`; it is stdlib-only
(`re` + `path_guard` + `interface`/`output`) and needs no new shared helper.
Queue rank: **fourth in the dev queue**, directly behind the pending
`secret_scan` (safety gate) — `test_report`/`traceback_explain` answer "does it
work / where did it break?", `secret_scan` answers "is it safe?", and this turns
the reviewed diff into a clean, ready-to-paste message so `git` no longer runs
on an improvised subject.
