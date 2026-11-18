# Proposal: `sast_scan` (dev)

Status: accepted by gate (2026-11-18) — built by dept/dev (commit 635f905) and merged to main by gate (2026-11-18, merge 431b8a6); live in `apps/sast_scan/`, checked off in `BATCH-QUEUE.md` and listed in README. Gate's post-merge `tests/sim_observe.py` (exit 0, all 43 checked manifests OK, 97-app catalog incl. sast_scan; severity counts, must_review rules, path-guard/caps and read_from_file + change_impact + change_scorecard hand-offs observed) is the final proof.
See `proposals/README.md`.

## Purpose (the weakness)

The coding loop now locates (`file_search`/`code_grep`/`code_outline`), authors
(`patch_sketch`/`test_scaffold`/`edit_plan`), verifies (`test_report`/
`assertion_audit`/`error_path_audit`/`flaky_detector`) and gates (`secret_scan`/
`lint_report`/`diff_review`/`scope_guard`/`dep_guard`/`api_diff`/
`change_scorecard`) every step — but **no gate checks code security structurally**.
VISION.md's first "what good looks like" lens is security, yet:

1. **Unsafe constructs ship green.** `eval`/`exec` on non-literals,
   `subprocess(..., shell=True)`, `pickle.loads`, SQL assembled by string
   formatting, `except: pass`, `assert`-as-validation, MD5/SHA1 for tokens, and
   network calls without `timeout` pass every existing gate. `secret_scan` finds
   credentials only; `prompt_injection_scan` scans *fetched text*, not source;
   `diff_review` is a small added-line heuristic table (`eval`/`exec` as a text
   token, not an AST call); `dep_guard` checks import *policy* only. None parses
   the code.
2. **Security review is improvised every turn.** With context rebuilt each turn,
   an agent re-scans a file by eye for dangerous patterns, inconsistently, and a
   small local model doesn't do it at all (VISION.md lens #3 — every wasted token
   is paid on EVERY turn).
3. **No human-inspectable security view.** A person stepping into the simulator
   sees a clean diff and a green scorecard with no "here are the three dangerous
   calls and why" view — the human-drivability rule fails exactly where the risk
   is highest.

`sast_scan` is a deterministic, read-only **AST static-application-security
auditor** for the coding loop: parse (never execute) path-guarded working-dir
`.py` files — or a bounded inline `sources` list — run a fixed, documented table
of AST detectors, and emit capped `{file, line, kind, rule, severity, reason,
snippet}` findings, per-severity counts, a `safe` flag, a `must_review` list, and
ready-to-paste `read_from_file` / `change_impact` / `change_scorecard` params.
Stdlib `ast`/`os`/`json`/`re` + `path_guard`, parse-only, tab-state, no I/O, no
execution, no new shared helper. Distinct from `secret_scan` (credential
patterns), `prompt_injection_scan` (untrusted fetched text), `diff_review`
(diff-line heuristics), `dep_guard` (import policy), `complexity_audit`
(complexity) and `lint_report` (parses an external linter's output; computes
nothing itself).

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "sast_scan",
    "name": "Static Security Audit",
    "description": (
        "Read-only AST static security auditor for the coding loop: parse (never "
        "execute) path-guarded .py files or inline sources, run fixed detectors "
        "for eval/exec, shell=True, unsafe deserialize, SQL string building, "
        "weak crypto, broad-except-pass, assert validation, hardcoded paths, "
        "unbounded network and dynamic import, and emit capped findings, severity "
        "counts, a safe flag and ready-to-paste read_from_file / change_impact "
        "/ change_scorecard next actions. Stdlib, tab-state, no execution, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🛡️",
    "parameters": [
        {"name": "op", "type": "string", "description": "audit|clear (default audit).", "required": False, "default": "audit", "enum": ["audit", "clear"]},
        {"name": "paths", "type": "list", "description": "List (or JSON string) of path-guarded .py paths to scan, relative to working_dir.", "required": False},
        {"name": "sources", "type": "list", "description": "Optional list of {name, code} inline sources (offline path, no file reads).", "required": False},
        {"name": "working_dir", "type": "string", "description": "Root for relative paths (path-guard scoped). Defaults to agent working_dir.", "required": False},
        {"name": "rules", "type": "list", "description": "Subset of the fixed rule ids to run (default all).", "required": False},
        {"name": "severity_floor", "type": "string", "description": "low|medium|high — lowest severity to emit (default low).", "required": False, "default": "low", "enum": ["low", "medium", "high"]},
        {"name": "max_files", "type": "integer", "description": "Max files/sources parsed (1-40).", "required": False, "default": 20},
        {"name": "max_rows", "type": "integer", "description": "Max finding rows emitted (1-60).", "required": False, "default": 25},
        {"name": "max_chars", "type": "integer", "description": "Per reason/snippet char cap (1-300).", "required": False, "default": 200},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when at least one file/source was parsed and a report was emitted.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "files_scanned", "type": "integer", "description": "Files/sources actually parsed.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{file,line,kind,rule,severity,reason,snippet}] rows ranked by severity desc then line asc.", "required": False},
        {"name": "counts", "type": "object", "description": "{high,medium,low} finding counts by severity.", "required": False},
        {"name": "safe", "type": "boolean", "description": "True when no high-severity finding is present.", "required": True},
        {"name": "must_review", "type": "list", "description": "Capped high-severity rule ids that require human review before commit.", "required": False},
        {"name": "focus_hint", "type": "string", "description": "Capped ready-to-paste read_from_file params at the top finding's file:line.", "required": False},
        {"name": "impact_hint", "type": "string", "description": "Capped ready-to-paste change_impact params for the function enclosing the top finding.", "required": False},
        {"name": "gate_hint", "type": "string", "description": "Capped ready-to-paste change_scorecard results JSON carrying sast_scan.safe.", "required": False},
        {"name": "rules_used", "type": "list", "description": "Rule ids actually run (post-subset).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when files/bytes/rows/chars were capped or a file window was cropped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty/malformed inputs, bad op/caps/rules/floor, path-guard denial or a parse failure.", "required": False},
    ],
    "config_schema": [
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Max finding rows emitted (1-60).", "required": False, "default": 25},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per reason/snippet cap (1-300).", "required": False, "default": 200},
        {"name": "severity_floor", "type": "string", "label": "Severity Floor", "description": "Lowest severity emitted (low|medium|high).", "required": False, "default": "low"},
    ],
}
```

## Handler plan (`handler.py`)

- Class `SastScanHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `ast`/`os`/`json`/`re` plus `apps/_lib/path_guard.resolve_fs_path` for
  guarded reads. No cross-app imports, no core edits, no file writes/shell/
  network I/O and **never executes** the scanned source (`ast.parse` only).
- **State:** last report echoed into this app's own tab via `_update_tabs`
  (tab-authoritative — no new module global); `op=clear` resets. Harness keys
  trusted; caps/rules/floor via `ctx.get_app_config` (i.e. `_app_config_from`)
  with in-action fallback.
- **Input:** accept `paths` as a JSON string or native list; if `sources` is
  present use it as the offline path (no file reads). Resolve each relative path
  under `working_dir` through `path_guard`; any denial (`/etc/passwd`, symlink
  escape) → clean `success=False` with no partial report. Read at most a bounded
  byte window per file (crop sets `truncated`). Validate `rules` against the
  fixed rule-id set, `severity_floor` against the enum, clamp all `max_*`; bad
  values → clean error, state unchanged. A syntax error in a file/source → that
  unit is skipped with a `truncated`-style note, never a crash.
- **Fixed detector table (documented, deterministic, AST-only):**
  `eval_exec` (HIGH — call to `eval`/`exec`/`compile` with a non-constant first
  arg), `shell_true` (HIGH — `os.system`/`os.popen`/`subprocess.*` with
  `shell=True` or a non-list command), `unsafe_deserialize` (HIGH —
  `pickle.load(s)`/`marshal.loads`/`yaml.load` without a SafeLoader/
  `jsonpickle.decode`), `sql_string_build` (HIGH — a formatted/`%`/`+`/f-string
  expression passed to `.execute`/`.executemany`), `weak_crypto` (MEDIUM —
  `hashlib.md5`/`sha1`, or `random.*` near token/password/secret names),
  `broad_except_pass` (MEDIUM — `except` bare/`Exception`/`BaseException` whose
  body is only `pass`/`...`), `assert_validation` (MEDIUM — `assert` on a
  call/comparison over user-ish names such as `input`/`request`/`param`),
  `dynamic_import` (MEDIUM — `__import__`/`importlib.import_module` with a
  non-constant arg), `unbounded_network` (MEDIUM — `requests.get/post`/`urlopen`
  with no `timeout` keyword), `hardcoded_path` (LOW — an absolute `/home`/`/etc`/
  `C:\` string literal). Only rules in `rules` (default all) run; findings below
  `severity_floor` are dropped.
- **Rows:** `{file, line, kind, rule, severity, reason, snippet}` with `reason` a
  capped fixed phrase and `snippet` a short, capped source line (never a full
  secret value). Ranked by `(severity desc, line asc, rule)`, capped to `max_rows`.
  `counts` = per-severity totals; `safe = (counts.high == 0)`;
  `must_review` = capped unique high-severity rule ids.
- **Ready-to-paste next actions (top finding, when present):** `focus_hint` =
  `read_from_file` params at `file:line`; `impact_hint` = `change_impact` params
  for the enclosing function name (found via a local parent map, no shared
  helper); `gate_hint` = a `change_scorecard`-shaped `results` JSON with
  `{"sast_scan":{"safe":<bool>}}`. With no findings, success stays true with
  empty rows, `safe=true` and a "no findings" hint.
- **generate_interface:** `interface.build_interface` — header
  `[sast_scan] (label)`,
  `Files: <n>  High: <h>  Medium: <m>  Low: <l>  Safe: <bool>`, capped
  `<severity> <rule> <file>:<line> <reason>` rows and a capped `Next:` line via
  `output.truncate_lines` (~50 lines). Empty hint:
  `execute with {"op":"audit","sources":[{name,code}]} (or "paths")`.
- **get_action_summary:** `sast_scan: <op> -> files=<n> high=<h> safe=<bool>`.
- **Safety:** deterministic, tab-state only, read-only on every other tab, no
  execution, no writes/network/shell I/O, no secrets echoed; bounded files/
  bytes/rows/chars; never mutates another tab. No new shared helper (reuses
  `interface`, `output`, `path_guard`).

## Simulator test steps (observe, don't assert)

1. `python main.py -s` → select agent → install/enable `sast_scan`,
   `read_from_file`, `change_impact`, `change_scorecard`.
2. `{"open_app":"sast_scan","params":{}}` → READ header + "audit" hint.
3. Audit inline `sources` containing one of each dangerous construct
   (`eval(x)`, `subprocess.run(cmd, shell=True)`, `pickle.loads(b)`,
   SQL via `%`, `except: pass`, `hashlib.md5(...)`, `assert user_input`,
   `requests.get(url)`, `"/etc/shadow"` literal) → READ ranked `rows` with the
   matching `rule`s/severities, `counts`, `safe=false` and `must_review` listing
   the high-severity rules.
4. READ `focus_hint`, `impact_hint`, `gate_hint`; paste `focus_hint` into
   `read_from_file` and `impact_hint` into `change_impact` → READ accepted
   params; paste `gate_hint` into `change_scorecard` → READ an `sast_scan` fail
   row.
5. Filter paths: `severity_floor="high"` → READ only high rows and updated
   `counts`; `rules=["broad_except_pass"]` → READ only that rule.
6. Clean path: a source of safe pure functions → READ empty `rows`, `safe=true`,
   `must_review=[]`.
7. Path-guard path: `paths=["/etc/passwd"]` → READ a clean `success=False`
   (no partial report) with the denial reason; a source with a syntax error →
   READ it skipped, not a crash.
8. Caps/edges: 12 sources with `max_files=8`, `max_rows=6` → READ
   `truncated=true` and exactly 6 rows.
9. Error paths: empty `sources`/`paths`, malformed JSON, `{"op":"nope"}`,
   `rules=["bogus"]`, `severity_floor="critical"` → each READ a clean
   `success=False`; `{"op":"clear"}` → READ empty.
10. `{"list_tabs":true}` → confirm a single sast-scan tab;
    `{"close_tab":"<id>"}` → close it.

## Owning dept: **dev**

Rationale: it is static analysis over source using the same toolset as
`code_outline` / `dep_guard` / `complexity_audit` (`ast` + `path_guard`,
parse-only, no execution), held in tab state with stdlib only and no new shared
helper. Queue rank: **first in the dev queue** — dev is fully built/idle (its only
pending app is `complexity_audit`) and every dev gate checks correctness, scope,
style, import policy or complexity, but nothing checks code *security*
structurally, so dangerous constructs pass every gate and are re-scanned by eye
each turn (VISION.md lens #1). It does not overlap `secret_scan` (credentials),
`prompt_injection_scan` (untrusted fetched text), `diff_review` (diff-line
heuristics), `dep_guard` (import policy), `complexity_audit` (complexity) or
`lint_report` (parses external linter output — computes nothing itself).
Proposed by ideate 2026-11-18.
