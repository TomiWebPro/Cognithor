# Proposal: `toolchain_probe` (dev)

Status: accepted by gate (2026-11-18) — built by dept/dev (commit 67b00e9; dev-check #6948 PASS) and merged to main by gate (2026-11-18); live in `apps/toolchain_probe/`, checked off in `BATCH-QUEUE.md` and listed in README (108 apps). See `proposals/README.md`.

## Purpose (the weakness)

The coding loop can locate code (`code_grep`, `code_outline`), edit it
(`patch_apply`, `edit_plan`), select tests (`test_selector`) and run them
(`terminal`, `python_sandbox`), then parse the result (`test_report`,
`lint_report`, `change_scorecard`). What it cannot do is answer **"what command
do I run in this repository?"**. Concretely:

1. **The run command is guessed every turn.** `test_selector` emits a fixed
   `python -m pytest -q <paths>` string regardless of the project; a repo whose
   `pyproject.toml`/`Makefile`/CI workflow says `make test` or `pytest -q -m
   "not slow"` is run with a mismatched command. A green result from the wrong
   command is false confidence, and a failed one wastes a turn re-deriving the
   invocation (VISION.md lens #3 — every wasted token is paid on EVERY turn).
2. **Non-test tooling is never discovered.** `lint_report` parses an external
   linter's output but does not know the project's lint command; typecheck and
   build commands have no discoverer at all. So an agent either skips those
   gates or improvises `ruff check .` / `mypy .` / `npm test` commands that may
   not match the installed toolchain.
3. **No human-inspectable toolchain view.** A person stepping into the simulator
   sees a selected test file and a raw log, but no compact line saying "test →
   `make test` (Makefile), lint → unknown, typecheck → `mypy .` (pyproject)".
   The human-drivability rule fails exactly where a wrong command burns budget.

`toolchain_probe` is a read-only, deterministic **project toolchain discoverer**
for the coding loop. From a path-guarded `working_dir` (or an inline
`configs_json` offline path), it scans a capped set of known config files
(`pyproject.toml`, `setup.cfg`, `tox.ini`, `pytest.ini`, `Makefile`,
`requirements*.txt`, `mypy.ini`, `.flake8`, `ruff.toml`, `package.json`,
`.github/workflows/*.yml`), extracts canonical commands for
`test | lint | typecheck | build` via fixed regex tables, and emits a per-task
`{task, command, source, confidence, reason}` map, an `unknown` gap list, a
ready-to-paste `terminal` command sketch (confirm gate preserved), a
`change_scorecard` hint carrying the discovered commands, and a
`test_selector` focus hint so the selected test paths get appended to the
discovered runner. It **never executes** anything — it emits params only.
Stdlib `json`/`re`/`os` + `apps._lib.path_guard`, tab-state, no new shared
helper.

Distinct from `test_selector` (maps changed files → test files and emits a
*hardcoded* pytest command; no project-config discovery), `lint_report`
(parses linter output, no command discovery), `terminal`/`python_sandbox`
(execute commands, do not discover them), `capability_match` (selects apps, not
shell commands), `git` (repository state, not build tooling) and
`change_scorecard` (aggregates finished gate flags, no toolchain knowledge).

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "toolchain_probe",
    "name": "Toolchain Probe",
    "description": (
        "Read-only project toolchain discoverer for the coding loop: scan "
        "path-guarded config files (or inline configs_json) for canonical "
        "test/lint/typecheck/build commands, emit a per-task command map with "
        "source and confidence, an unknown gap list and ready-to-paste terminal "
        "/ change_scorecard / test_selector params. Path-guarded, stdlib, no "
        "execution."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧭",
    "parameters": [
        {"name": "op", "type": "string", "description": "probe|list|clear (default probe). probe scans and reports; list re-reads the last report.", "required": False, "default": "probe", "enum": ["probe", "list", "clear"]},
        {"name": "working_dir", "type": "string", "description": "Path-guarded project root to scan (default agent working dir). Reads are guarded by apps._lib.path_guard.", "required": False},
        {"name": "configs_json", "type": "string", "description": "Offline path: JSON list of {path,text} config-file contents to scan instead of disk (no I/O).", "required": False, "default": "[]"},
        {"name": "tasks", "type": "string", "description": "Comma list of tasks to discover: test,lint,typecheck,build (default all four).", "required": False, "default": "test,lint,typecheck,build"},
        {"name": "max_files", "type": "integer", "description": "Max config files scanned (1-40, default 20).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per-command/reason char cap (1-400, default 200).", "required": False, "default": 200},
        {"name": "max_unknown", "type": "integer", "description": "Max unknown-task gap rows (1-10, default 4).", "required": False, "default": 4},
        {"name": "include_convention", "type": "boolean", "description": "When no config declares a task, emit a low-confidence convention hint (pytest for test) rather than unknown (default true).", "required": False, "default": True},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op completed (unknown tasks are a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "working_dir", "type": "string", "description": "Directory probed (sanitized).", "required": False},
        {"name": "files_scanned", "type": "list", "description": "Capped {path,found} rows of config files inspected.", "required": False},
        {"name": "commands", "type": "object", "description": "Map task -> {command,source,confidence,reason,source_path} for discovered tasks.", "required": False},
        {"name": "primary", "type": "string", "description": "Highest-confidence discovered command (test first, then lint, typecheck, build), or empty.", "required": False},
        {"name": "unknown", "type": "list", "description": "Capped [{task,reason,convention_hint}] rows for tasks with no declared command.", "required": False},
        {"name": "run_hint", "type": "string", "description": "Ready-to-paste terminal params carrying the discovered command + a confirm=true reminder (never pre-confirmed).", "required": False},
        {"name": "scorecard_hint", "type": "string", "description": "Ready-to-paste change_scorecard results JSON with discovered command names as evidence.", "required": False},
        {"name": "selector_hint", "type": "string", "description": "Ready-to-paste test_selector params so selected test paths append to the discovered test command.", "required": False},
        {"name": "clean", "type": "boolean", "description": "True when every requested task has a declared (not convention-only) command.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when files/tasks/rows/chars were capped.", "required": False},
        {"name": "denied_paths", "type": "list", "description": "Capped path-guard denials (never silently skipped).", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed configs_json, bad op/tasks/caps, unreadable directory.", "required": False},
    ],
    "config_schema": [
        {"name": "max_files", "type": "integer", "label": "Max Files", "description": "Max config files scanned (1-40).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per command/reason char cap (1-400).", "required": False, "default": 200},
        {"name": "include_convention", "type": "boolean", "label": "Convention Hints", "description": "Emit low-confidence convention hints for undeclared tasks.", "required": False, "default": True},
    ],
}
```

## Handler plan (`handler.py`)

- Class `ToolchainProbeHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`,
  `path_guard`). Stdlib `json`/`re`/`os`. No cross-app imports, no core edits, no
  shell/network/execution — it *reads configuration text* and *emits params*.
- **Sources:** when `configs_json` is supplied, scan it in-memory (fully
  offline, no I/O); otherwise resolve `working_dir` via
  `apps._lib.path_guard.resolve_fs_path` (the same guard every read-only dev app
  uses), cap the file list, and read only the recognized config filenames with
  a per-file byte cap. Any path-guard denial is reported in `denied_paths`,
  never silently dropped.
- **Fixed extraction tables (documented, deterministic):**
  `pyproject.toml` → `[tool.pytest.ini_options]`, `[tool.ruff]`, `[tool.mypy]`
  sections; `setup.cfg`/`tox.ini`/`pytest.ini` → `[testenv:...]`/`[tool:pytest]`
  commands; `Makefile` → `test:`, `lint:`, `typecheck:`, `build:` recipe lines;
  `package.json` → `scripts.test|lint|typecheck|build`; CI workflows →
  `run:` lines containing pytest/ruff/mypy/npm. Each match records the exact
  command line, the source file/line, and a confidence rank
  (native config > Makefile > CI > package.json > convention).
- **Priority + gaps:** for each requested task take the highest-confidence
  declared match; ties break by source-file order. No declared match → either a
  low-confidence `convention_hint` (`include_convention=true`) or an `unknown`
  row with a fixed reason ("no test command declared in scanned config"),
  never a fabricated command. `clean = every requested task declared`.
- **Handoffs:** `run_hint` = `terminal` params `{command:<primary>, working_dir,
  confirm_reminder:true, timeout_seconds:...}` — the emitted command is a
  *suggestion* and still goes through terminal's real confirm gate;
  `scorecard_hint` = a `change_scorecard`-shaped results JSON naming the
  discovered commands; `selector_hint` = `test_selector` params so the agent
  can append selected paths to the discovered runner rather than the hardcoded
  one. Omit each with a hint when nothing was discovered.
- **generate_interface:** `interface.build_interface` — header
  `[toolchain_probe] (label)`, line `Files: <n>  Tasks: <t>  Found: <f>  Unknown: <u>  Clean: <bool>`,
  capped `<task> -> <command> (<source>, <confidence>)` rows, capped `Unknown:`
  / `Denied:` lines and a capped `Next:` line via `output.truncate_lines`
  (~50 lines). Empty hint: `execute with {"configs_json":[{...}]}` or
  `{"working_dir":"..."}`.
- **get_action_summary:** `toolchain_probe: <op> -> files=<n> found=<f>/<t> clean=<bool>`.
- **Safety:** deterministic, read-only (path-guarded reads only), tab-state via
  `_update_tabs`, no shell/network/writes/execution/secrets; bounded
  files/tasks/rows/chars; never mutates or runs another app. No new shared
  helper (reuses `interface`/`output`/`path_guard`).

## Simulator test steps (observe, don't assert)

1. `python main.py -s` → select agent → install/enable `toolchain_probe`,
   `terminal`, `test_selector`, `change_scorecard`, `lint_report`.
2. `{"open_app":"toolchain_probe","params":{}}` → READ header + "provide configs_json or working_dir" hint.
3. Offline path: `configs_json` with a `pyproject.toml` declaring
   `[tool.pytest.ini_options] addopts = "-q -m 'not slow'"` and a `Makefile`
   with `test: pytest -q` / `lint: ruff check .` → READ `files_scanned`,
   `commands.test` = `pytest -q` (source Makefile, high confidence),
   `commands.lint` = `ruff check .`, `unknown` for typecheck/build, `clean=false`.
4. READ `run_hint`, `scorecard_hint`, `selector_hint`; paste `run_hint` into
   `terminal` → READ the command accepted only after the agent sets confirm;
   paste `selector_hint` into `test_selector` → READ selected test paths; paste
   `scorecard_hint` into `change_scorecard` → READ the toolchain evidence row.
5. Convention path: `include_convention=true` with an empty config set → READ
   `unknown` rows carrying a low-confidence `pytest` convention hint,
   `primary` populated but `clean=false`; `include_convention=false` → READ
   `unknown` with an empty convention hint and no primary.
6. Priority path: declare `test` in both `pyproject.toml` and CI workflow →
   READ the native-config command winning with a fixed reason; a second run
   with the pyproject removed → READ the CI command now selected.
7. Guarded-disk path: `working_dir` on a temp project with a `Makefile` → READ
   the discovered command; `working_dir="/etc"` → READ `denied_paths` with a
   clean path-guard denial and no fabricated command.
8. Edge/error: `tasks="test,lint"` → READ only two tasks in the map;
   `max_files=1`, `max_chars=8`, `max_unknown=1` → READ `truncated=true`;
   malformed `configs_json`, bad `op`, bad `tasks`, unreadable directory → each
   READ a clean `success=False`.
9. `op=list` → READ the last report; `op=clear` → READ empty.
10. `{"list_tabs":true}` → confirm a single toolchain-probe tab;
    `{"close_tab":"<id>"}` → close it.

## Owning dept: **dev**

Rationale: it is coding-loop tooling beside `test_selector`, `lint_report`,
`terminal` and `change_scorecard` — read-only/path-guarded, stdlib, tab-state,
no execution, no new shared helper, and it emits params only. Queue rank:
**first in the dev queue** (ahead of the still-pending `regression_proof` line)
— dev has a deep locate/edit/test/gate stack, yet the command that starts a
test/lint/typecheck run is still hardcoded or guessed each turn, so a green
result can come from the wrong invocation (VISION.md lens #3). This cheap
discovery front makes every downstream verification gate use the project's real
commands. It does not overlap `test_selector` (file→test mapping with a fixed
command), `lint_report` (parses output), `terminal`/`python_sandbox`
(execution), `capability_match` (app selection) or `git` (repository state).
Proposed by ideate 2026-11-18.
