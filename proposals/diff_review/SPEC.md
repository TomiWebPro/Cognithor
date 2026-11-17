# Proposal: `diff_review` (dev)

Status: accepted by gate (2026-11-17) — built by dept/dev and merged to main by gate (2026-11-17); live in `apps/diff_review/`. See `proposals/README.md`.

## Purpose (the weakness)
The coding loop has a gate for every dimension *except meaning*:
`test_selector` picks tests, `test_report` reads the result,
`traceback_explain` diagnoses a failure, `secret_scan` checks "is it safe to
commit?", `lint_report` checks "is it stylistically clean?", and `commit_message`
writes the message. Nothing answers **"is this change itself sane?"** before
`git commit`. Agents therefore:

1. **Commit obvious mistakes in added lines.** A debug `print`, a bare
   `except: pass`, a freshly added `TODO`, a commented-out block, or a new
   `eval`/`os.system` call ships because no gate looks at the *content* of the
   added lines — `secret_scan` only matches credentials and `lint_report` only
   parses linter output.
2. **Break callers silently.** A changed public signature (`def f(a)` →
   `def f(a, b)`) with no accompanying test change passes every existing gate;
   `code_outline` can list importers but does not tie them to the current diff.
3. **Lose the review each turn.** Context is rebuilt every turn, so the same
   diff is re-read and re-judged ad hoc, inconsistently (VISION.md "every
   wasted token ... is paid on EVERY turn", lens #3).

`diff_review` is a read-only, deterministic **heuristic pre-commit diff
reviewer**: parse a unified diff (explicit `text` or a path-guarded diff file),
scan **added lines only** with inspectable rules, pair removed/added `def`/`class`
lines to flag signature changes, note whether a test file appears in the diff,
and emit capped `{path, line, rule, severity, reason, snippet}` findings with a
`ready` flag and a ready-to-paste focus hint. It does **not** execute code, run
a linter, or make the commit; the agent fixes findings then runs
`secret_scan`/`lint_report`/`git`. Stdlib `re` + path_guard, tab-state, fully
human-observable in the simulator. Distinct from `secret_scan` (credentials),
`lint_report` (tool output) and `text_diff` (produces the diff).

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "diff_review",
    "name": "Diff Review",
    "description": (
        "Read-only heuristic pre-commit reviewer: parse a unified diff, scan "
        "added lines for debug prints, bare excepts, TODOs, commented code, "
        "eval/exec/shell calls and public-signature changes without tests; emit "
        "capped findings, a ready flag and a focus hint. Path-guarded, stdlib, "
        "no execution/no writes."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🔍",
    "parameters": [
        {"name": "op", "type": "string", "description": "review|clear (default review).", "required": False, "default": "review", "enum": ["review", "clear"]},
        {"name": "text", "type": "string", "description": "Unified diff text (primary offline path).", "required": False},
        {"name": "path", "type": "string", "description": "Path-guarded file containing a unified diff (e.g. saved text_diff output).", "required": False},
        {"name": "working_dir", "type": "string", "description": "Base dir for relative `path` (default runner working_dir).", "required": False, "default": ""},
        {"name": "fail_on", "type": "list", "description": "Rule ids/severities that force ready=false; default ['high'].", "required": False},
        {"name": "ignore_rules", "type": "list", "description": "Rule ids to skip (e.g. ['todo','debug']).", "required": False},
        {"name": "max_files", "type": "integer", "description": "Max diff files parsed (1-100).", "required": False, "default": 40},
        {"name": "max_findings", "type": "integer", "description": "Max findings emitted (1-100).", "required": False, "default": 40},
        {"name": "max_lines", "type": "integer", "description": "Max diff lines parsed (1-5000).", "required": False, "default": 1500},
        {"name": "max_chars", "type": "integer", "description": "Per snippet/reason char cap (max 1000).", "required": False, "default": 300},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a review completed (findings or clean are both success).", "required": True},
        {"name": "ready", "type": "boolean", "description": "True when no finding matches fail_on (clean enough to commit).", "required": False},
        {"name": "findings", "type": "list", "description": "Capped [{path, line, rule, severity, reason, snippet}] rows.", "required": False},
        {"name": "by_severity", "type": "object", "description": "Counts per severity (high/medium/low).", "required": False},
        {"name": "finding_count", "type": "integer", "description": "Number of findings emitted.", "required": False},
        {"name": "files", "type": "list", "description": "Capped changed-file paths parsed from the diff.", "required": False},
        {"name": "test_touched", "type": "boolean", "description": "True when a test file appears in the diff.", "required": False},
        {"name": "focus_hint", "type": "string", "description": "Ready-to-paste read_from_file/code_grep params for the top finding.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when files/lines/findings/text were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty/no-diff input, path-guard denial or malformed input.", "required": False},
    ],
    "config_schema": [
        {"name": "max_findings", "type": "integer", "label": "Max Findings", "description": "Maximum findings emitted (1-100).", "required": False, "default": 40},
        {"name": "max_lines", "type": "integer", "label": "Max Lines", "description": "Maximum diff lines parsed (1-5000).", "required": False, "default": 1500},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per snippet/reason char cap (max 1000).", "required": False, "default": 300},
    ],
}
```

## Handler plan (`handler.py`)
- Class `DiffReviewHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`path_guard`,
  `interface`, `output`). No cross-app imports, no core edits, no execution.
- **Input/guard:** prefer explicit `text`; else resolve `path` via
  `apps/_lib/path_guard.resolve_fs_path` (relative anchored at `working_dir`),
  reject paths resolving outside allowed roots with a clean `success=False`
  error. Cap `max_lines`. Reject input with no `diff --git`/`@@` hunk header as
  "no unified diff found".
- **Parse:** regex over `diff --git a/... b/...`, `+++ b/<path>`, `@@ -a,b +c,d @@`
  (new-side line numbers) and `+`/`-` lines; track current file and new-side
  line number; collect changed-file paths; cap files/lines. Detect a test file
  by `test_*.py`/`*_test.py` name or a `tests/`/`spec/` path component →
  `test_touched`.
- **Rules (added `+` lines only, each an inspectable `reason`):**
  `debug` (`print(`, `logging.*debug(`, `console.log`), `bare_except`
  (`except:`), `swallow` (`except ... :` followed by `pass`/`...`), `todo`
  (`TODO`/`FIXME`/`XXX`/`HACK`), `commented_code` (commented-out `def`/`import`/
  assignment), `dangerous_call` (`eval(`, `exec(`, `os.system`, `subprocess.*shell=True`),
  `validation_removed` (removed `-` line containing `assert`/`raise`/`if not`),
  `signature_change` (paired removed+added `def`/`class` line with same name,
  different parameters). `secret_scan` remains the authority for credentials —
  no entropy/secret detection here. `ignore_rules` drops ids; findings sorted
  high→low by severity then file/line; cap `max_findings`.
- **Result:** `ready = not any(f.severity in fail_on)` (default `fail_on=['high']`;
  a signature change with `test_touched=False` is high). `focus_hint` is a
  ready-to-paste `read_from_file`/`code_grep` params sketch for the top finding.
  Clean diff → `ready=True`, zero findings, `success=True`. Echo into self-tab
  via `_update_tabs` under `_tab_label`; caps via `ctx.get_app_config` with an
  in-action fallback (issue #107 trusted-key handling). `op=clear` resets the
  tab.
- **generate_interface:** `interface.build_interface` — header
  `[diff_review] (label)`, `Ready: yes/no  Findings: N (H/M/L)  Files: F  TestTouched: yes/no`,
  capped `<path>:<line> [severity] rule — reason` rows and a `Focus:` line via
  `output.truncate_lines` (~50 lines). Empty hint:
  `execute with {"text": "<unified diff>"}` or `{"path": "change.diff"}`.
- **get_action_summary:** `diff_review: findings=N ready=<bool> files=F`.
- **Safety:** deterministic, read-only, stdlib only; path-guarded file reads,
  no shell/network/writes/execution, no secrets echoed; bounded parse/output.
  No new shared helper (reuses `path_guard`/`interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `diff_review`.
2. `{"open_app": "diff_review", "params": {}}` → READ header + "Not executed
   yet" hint.
3. `execute` with a sample diff adding `print("dbg")`, `except:`, `# TODO: fix`,
   and `os.system("...")` → READ `Ready: no`, findings with `debug`,
   `bare_except`, `todo`, `dangerous_call` rules and a `Focus:` hint.
4. Execute a clean diff (rename a variable, add a docstring) → READ
   `Ready: yes`, `Findings: 0`, `success=True`.
5. A diff changing `def calc(a):` → `def calc(a, mode):` with no test file →
   READ a high `signature_change` finding and `TestTouched: no`; add a
   `tests/test_calc.py` hunk → READ `test_touched=True` and the finding
   downgraded/note updated.
6. `{"ignore_rules": ["todo", "debug"]}` → READ those rows removed;
   `{"fail_on": []}` → READ `Ready: yes` even with low findings.
7. `{"path": "change.diff"}` (seeded working-dir file) → READ same findings as
   the inline text; `{"path": "/etc/passwd"}` → READ clean `success=False`
   path-guard denial; `{"text": "not a diff"}` → READ "no unified diff found".
8. `{"max_findings": 1}` / `{"max_lines": 5}` → READ `truncated=True`;
   `{"op": "clear"}` → READ header reset.
9. `{"list_tabs": true}` → confirm `_update_tabs` kept a single review tab;
   `{"close_tab": "<id>"}` → close loop.

## Owning dept: **dev**
Rationale: it is the missing semantic review gate of the coding loop, beside
`secret_scan` (safety) and `lint_report` (style) — path-guarded, stdlib-only,
tab-state, no new shared helper. Queue rank: **second in the dev queue**,
behind the pending `test_selector` (first): `test_selector`→`test_report`
establish correctness and `secret_scan`/`lint_report` establish safety/style;
this reviews the diff's meaning last, immediately before `commit_message`/`git`,
so agents stop committing debug prints, swallowed errors and untested signature
changes. Distinct from `text_diff` (which produces the diff under review).
