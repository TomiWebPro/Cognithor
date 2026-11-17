# Proposal: `scope_guard` (dev)

Status: accepted by gate (2026-11-17) — built by dept/dev and merged to main by gate (2026-11-17); live in `apps/scope_guard/`. See `proposals/README.md`.

## Purpose (the weakness)
The coding loop now has gates for correctness (`test_selector`/`test_report`),
diagnosis (`traceback_explain`), safety (`secret_scan`), style (`lint_report`),
diff meaning (`diff_review`) and messaging (`commit_message`). It has **no gate
for change scope** — whether the agent touched only the files it was asked to.
Agents therefore:

1. **Commit collateral edits.** An incidental formatting pass, an unrelated
   refactor, a generated `__pycache__/*.pyc`, a stray `.env`/`*.key`, or a
   scratch `*.tmp` rides along in the diff. None of the existing gates ask "is
   this file even part of the task?", and `diff_review` reviews added-line
   *meaning*, not file membership.
2. **Re-derive scope every turn.** With context rebuilt each turn, the mental
   allow/deny list is reconstructed ad hoc and inconsistently (VISION.md lens
   #3 — every wasted token is paid on EVERY turn).
3. **Cannot see scope in the simulator.** A human stepping in sees the diff but
   no compact in-scope / out-of-scope verdict with the reason each path was
   excluded.

`scope_guard` is a read-only, deterministic **change-scope gate**: parse a
unified diff (explicit `text` or path-guarded diff file), normalize the changed
file paths, classify each against a named scope's deny/allow globs (plus
path-traversal and generated-file guards), and emit capped
`{path, decision, rule, reason}` rows, an `clean` flag and a ready-to-paste
focus hint. It does **not** edit, revert, or commit anything — the agent fixes
the diff then runs `diff_review`/`secret_scan`/`git`. Stdlib `re`/`fnmatch` +
path_guard, tab-state, fully human-observable in the simulator. Distinct from
`diff_review` (added-line meaning), `secret_scan` (credentials) and `text_diff`
(which produces the diff under inspection).

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "scope_guard",
    "name": "Scope Guard",
    "description": (
        "Read-only change-scope gate: parse a unified diff, classify each changed "
        "path against named deny/allow globs plus traversal and generated-file "
        "guards, emit capped in/out-of-scope findings, a clean flag and a focus "
        "hint. Path-guarded, stdlib, no execution/no writes."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🛡️",
    "parameters": [
        {"name": "op", "type": "string", "description": "define|check|list|clear (default check).", "required": False, "default": "check", "enum": ["define", "check", "list", "clear"]},
        {"name": "scope_id", "type": "string", "description": "Named scope (default 'default').", "required": False, "default": "default"},
        {"name": "text", "type": "string", "description": "Unified diff text (primary offline path).", "required": False},
        {"name": "path", "type": "string", "description": "Path-guarded file containing a unified diff (e.g. saved text_diff output).", "required": False},
        {"name": "working_dir", "type": "string", "description": "Base dir for relative `path` (default runner working_dir).", "required": False, "default": ""},
        {"name": "allow_globs", "type": "list", "description": "Paths matching at least one glob are in scope; empty = allow all not denied. Used by define/check.", "required": False},
        {"name": "deny_globs", "type": "list", "description": "Paths matching any glob are out of scope; checked first. Defaults to generated/secret files on define.", "required": False},
        {"name": "max_files", "type": "integer", "description": "Max changed files parsed (1-100).", "required": False, "default": 40},
        {"name": "max_findings", "type": "integer", "description": "Max findings emitted (1-100).", "required": False, "default": 40},
        {"name": "max_chars", "type": "integer", "description": "Per reason/path char cap (max 1000).", "required": False, "default": 300},
        {"name": "max_scopes", "type": "integer", "description": "Max named scopes retained (1-30).", "required": False, "default": 12},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op applied (an out-of-scope verdict is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "scope_id", "type": "string", "description": "Named scope affected.", "required": False},
        {"name": "clean", "type": "boolean", "description": "True when every changed path is in scope (out_scope_count == 0).", "required": False},
        {"name": "changed_count", "type": "integer", "description": "Number of changed file paths parsed from the diff.", "required": False},
        {"name": "in_scope_count", "type": "integer", "description": "Paths classified in.", "required": False},
        {"name": "out_scope_count", "type": "integer", "description": "Paths classified out.", "required": False},
        {"name": "findings", "type": "list", "description": "Capped [{path, decision, rule, reason}] rows.", "required": False},
        {"name": "out_paths", "type": "list", "description": "Capped list of out-of-scope paths (ready to narrow/revert).", "required": False},
        {"name": "allow_globs", "type": "list", "description": "Effective allow globs used for the check.", "required": False},
        {"name": "deny_globs", "type": "list", "description": "Effective deny globs used for the check.", "required": False},
        {"name": "focus_hint", "type": "string", "description": "Ready-to-paste read_from_file params sketch for the first out-of-scope path.", "required": False},
        {"name": "scopes", "type": "list", "description": "Capped [{scope_id, allow, deny}] overview (list).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when files/findings/scopes/text were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty/no-diff input, path-guard denial or malformed globs.", "required": False},
    ],
    "config_schema": [
        {"name": "max_findings", "type": "integer", "label": "Max Findings", "description": "Maximum findings emitted (1-100).", "required": False, "default": 40},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per reason/path char cap (max 1000).", "required": False, "default": 300},
        {"name": "max_scopes", "type": "integer", "label": "Max Scopes", "description": "Maximum named scopes retained (1-30).", "required": False, "default": 12},
    ],
}
```

## Handler plan (`handler.py`)
- Class `ScopeGuardHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`path_guard`,
  `interface`, `output`). No cross-app imports, no core edits, no execution,
  no writes.
- **State:** canonical `scopes` dict keyed by `agent_id` then `scope_id`,
  echoed into this app's own tab via `_update_tabs` under the same `_tab_label`
  so it survives the per-turn context rebuild (the `failure_recovery`/
  `task_board` tab-authoritative pattern — no new #115 global). An explicit
  `scopes_state` param always wins so a human can seed/transplant state.
  Harness keys trusted/injected (#107); caps via `ctx.get_app_config` with an
  in-action fallback.
- **Ops:**
  - `define` — create/replace a named scope from `allow_globs`/`deny_globs`;
    when `deny_globs` is omitted on define, apply a safe default set
    (`*.pyc`, `__pycache__/*`, `*.tmp`, `*.log`, `.env*`, `*.key`, `*.pem`),
    cap scopes at `max_scopes`.
  - `check` — prefer explicit `text`; else resolve `path` via
    `apps/_lib/path_guard.resolve_fs_path` (relative anchored at
    `working_dir`), rejecting outside-root paths with a clean `success=False`
    error. Cap `max_files`. Parse `diff --git a/... b/...` / `+++ b/<path>` /
    `@@` hunk headers; collect changed paths from the `b/` side; a diff with
    no `+++ b/` path is "no unified diff found".
  - **Path classification** (per path, in order, each with an inspectable
    `reason`): strip a leading `./`; an absolute path or any `..` component →
    `decision=out, rule=traversal`. Else if `fnmatch.fnmatchcase` on the
    normalized path (and on its basename) matches any effective deny glob →
    `out, rule=deny`. Else if effective allow globs are non-empty and none
    match → `out, rule=implicit-deny`. Else → `in, rule=default-allow` or
    `in, rule=allow`. `clean = (out_scope_count == 0)`; an out-of-scope verdict
    is `success=True` (a valid result, not an error). `out_paths` and a
    ready-to-paste `read_from_file` `focus_hint` for the first out path are
    emitted; findings sorted out-first, cap `max_findings`.
  - `list` — capped scope overview; `clear` — remove a scope (all with
    `scope_id=''`). Invalid `op`, malformed globs, missing diff → clean
    `success=False` errors.
- **generate_interface:** `interface.build_interface` — header
  `[scope_guard] (label)`, `Scope: <id>  Clean: yes/no  Files: N (in=I out=O)`,
  capped `<path> [out] <rule> — <reason>` rows, an effective allow/deny globs
  line and a `Next:` focus hint via `output.truncate_lines` (~50 lines). Empty
  hint: `execute with {"op": "define", "scope_id": "fix", "allow_globs": ["apps/**", "tests/**"]}` then `{"text": "<unified diff>"}`.
- **get_action_summary:** `scope_guard: <scope_id> clean=<bool> files=N out=O`.
- **Safety:** deterministic, read-only, stdlib only; path-guarded diff-file
  reads, no shell/network/writes/execution, no secrets echoed; bounded
  scopes/files/findings/chars. No new shared helper (reuses
  `path_guard`/`interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `scope_guard`.
2. `{"open_app": "scope_guard", "params": {}}` → READ header + "Not executed
   yet" hint.
3. `{"op": "define", "scope_id": "fix", "allow_globs": ["apps/**", "tests/**"]}`
   → READ the scope row with default deny globs.
4. `check` with a diff touching only `apps/git/handler.py` and
   `tests/test_git.py` → READ `Clean: yes`, `out=0`, both rows `in/allow`.
5. Add an `out/` scratch-file hunk and a `*.pyc` hunk → READ two `out` rows
   (`implicit-deny`, `deny`), `Clean: no`, `out_paths` and a `read_from_file`
   `focus_hint`.
6. A hunk on `../../etc/passwd` and one on `/tmp/x` → READ `rule=traversal`
   rows; confirm `clean=False`.
7. `check` with no allow globs (`{"allow_globs": [], "deny_globs": []}` on a
   new scope) → READ unchanged diff paths classified `in/default-allow`.
8. `{"path": "change.diff"}` (seeded working-dir file) → READ same findings as
   inline text; `{"path": "/etc/passwd"}` → READ clean `success=False`
   path-guard denial; `{"text": "not a diff"}` → READ "no unified diff found".
9. `{"op": "list"}` → READ scope overview; `{"max_findings": 1}` → READ
   `truncated=True`; `{"op": "clear", "scope_id": "fix"}` → list READ empty.
10. `{"list_tabs": true}` → confirm `_update_tabs` kept a single scope tab;
    `{"close_tab": "<id>"}` → close loop.

## Owning dept: **dev**
Rationale: it is the missing change-scope gate of the coding loop, beside
`diff_review` (meaning), `secret_scan` (safety) and `lint_report` (style) —
path-guarded, stdlib-only, tab-state, no new shared helper. Queue rank:
**second in the dev queue**, behind the pending `test_selector` (first):
`test_selector`→`test_report` establish correctness and the reviewer gates
establish quality; this guards *which files* are in the diff immediately before
`commit_message`/`git`, so agents stop committing collateral edits. Distinct
from `diff_review` (which reviews added-line content, not file membership).
