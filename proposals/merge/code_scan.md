# MERGE SPEC — `code_scan` cluster (A)

Status: proposed (merge plan only — NO code edits, NO new apps built).
Scope: 13 live apps + 1 queued proposal folded as a mode.

## 1. Overlap table

All refs are `apps/<id>/manifest.py` + `apps/<id>/handler.py` (header
docstrings confirm the behavior).

| Apps (overlap group) | Duplicated behavior | File refs |
|---|---|---|
| sast_scan, complexity_audit, dup_code_scan, dead_symbol_scan, dep_guard, assertion_audit, error_path_audit | Same engine shape: parse bounded `.py` (path-guarded files or inline sources) with `ast`, never execute; capped rows + counts + boolean gate flag + `max_files/max_rows/max_chars` caps + syntax-error `skipped` rows | `apps/sast_scan/manifest.py`, `apps/complexity_audit/manifest.py`, `apps/dup_code_scan/manifest.py`, `apps/dead_symbol_scan/manifest.py`, `apps/dep_guard/manifest.py`, `apps/assertion_audit/manifest.py`, `apps/error_path_audit/manifest.py` |
| lint_report, secret_scan, prompt_injection_scan | Same engine shape: scan bounded text (inline `text` or path-guarded `path`) with fixed regex/table rules; capped `{line, rule, severity, snippet}` findings + boolean flag (`ok` / `ok` / `safe`) | `apps/lint_report/manifest.py`, `apps/secret_scan/manifest.py`, `apps/prompt_injection_scan/manifest.py` |
| diff_review, scope_guard | Both parse the same input — a unified diff (`text` or path-guarded `path`) — and emit per-path findings + a `focus_hint`. `scope_guard` classifies *which paths* are in scope; `diff_review` scans *added lines* for smells. One diff-parse front end serves both | `apps/diff_review/manifest.py`, `apps/scope_guard/manifest.py` |
| sast_scan, secret_scan, diff_review | Same finding triple: `eval/exec/shell` and dangerous calls flagged by the sast AST table, by diff added-line heuristics, and (for embedded keys) secret regexes — one unsafe line reported 2–3× with incomparable severities | `apps/sast_scan/manifest.py` (`eval_exec`, `shell_true` rules), `apps/diff_review/manifest.py` (`dangerous_call` rule), `apps/secret_scan/manifest.py` |
| lint_report, dead_symbol_scan | Same unused-symbol finding counted twice (linter `F841`/pyflakes output vs AST zero-reference rows) | `apps/lint_report/manifest.py`, `apps/dead_symbol_scan/manifest.py` |
| dep_guard, dependency_audit | Adjacent lenses on the same question ("are my dependencies/imports allowed?"): import-policy + cycles vs manifest hygiene (unpinned/VCS/prerelease/license/risky names). Both emit advisory findings + verify/params hints, never a fabricated CVE | `apps/dep_guard/manifest.py`, `apps/dependency_audit/manifest.py` |
| assertion_audit, error_path_audit | Both emit ready-to-paste `test_scaffold` raises-case params for the same gap (weak test ↔ untested error path); both join test files to source symbols by name | `apps/assertion_audit/manifest.py` (`scaffold_params`), `apps/error_path_audit/manifest.py` (`scaffold_params`) |
| sast_scan, complexity_audit, dup_code_scan, dead_symbol_scan | All four emit ready-to-paste `change_impact` params for the same top hotspot/symbol — four tabs handing the same next step | `apps/sast_scan/manifest.py` (`impact_hint`), `apps/complexity_audit/manifest.py` (`top_hint`), `apps/dup_code_scan/manifest.py` (`impact_hint`), `apps/dead_symbol_scan/manifest.py` (`impact_params`) |
| lint_report, sast_scan, secret_scan, complexity_audit, dup_code_scan, dead_symbol_scan, dep_guard, diff_review, scope_guard, prompt_injection_scan, assertion_audit, error_path_audit | Every app emits its own boolean gate verdict under a different name (`ok`, `safe`, `clean`, `trustworthy`, `ready`) on a different severity scale (`error/warning/info` vs `high/medium/low` vs `critical/high/medium/low` vs boolean). No two verdicts are comparable, so the agent re-prioritizes by eye every turn | all 13 `apps/<id>/manifest.py` outputs |
| finding_triage (queued, `proposals/finding_triage/SPEC.md`) | Normalizes severity across scanners, dedupes by `(file, symbol, message)` signature, ranks by `severity × effort` into a fix backlog with per-finding `handler_hint`. This is the missing triage step for ALL of the above — folded as a mode, not a 14th app | `proposals/finding_triage/SPEC.md` |

## 2. Survivor design — one app: `code_scan`

One tab-state, offline, read-only app. The `mode` param selects the lens;
every mode keeps its current input/output contract (params/outputs below are
the union of the existing manifests, namespaced per mode where they clash).
Extension-only: imports `core.app.app_manager.AppHandler` + `apps/_lib.*`
only; stdlib `ast/json/re/collections`; no execution, no writes, no network;
paths are path-guarded reads only (`apps/_lib/path_guard`).

### 2.1 Enriched manifest sketch

```python
MANIFEST = {
    "app_id": "code_scan",
    "name": "Code Scan",
    "description": (
        "Read-only unified static-analysis gate for the coding loop: one mode "
        "param selects lint/sast/secret/complexity/clone/dead/import/dep/"
        "assert/error/diff/scope/ingest lenses over path-guarded code, diffs "
        "or text; every finding is severity-normalized to a fixed "
        "critical/high/medium/low scale and triage/sweep modes emit a ranked "
        "fix backlog with per-finding handler hints. Stdlib, tab-state, no I/O."
    ),
    "parameters": [
        {"name": "mode", "type": "string", "required": True, "enum": [
            "lint", "sast", "secret", "complexity", "clones", "dead",
            "imports", "deps", "asserts", "errors", "diff", "scope",
            "ingest", "triage", "sweep"]},
        # shared transport (all modes)
        {"name": "op", "type": "string", "default": "run",
         "enum": ["run", "list", "clear"]},
        {"name": "text", "type": "string", "default": ""},
        {"name": "path", "type": "string", "default": ""},
        {"name": "paths", "type": "string", "default": ""},
        {"name": "sources_json", "type": "string", "default": "[]"},
        {"name": "working_dir", "type": "string", "default": ""},
        {"name": "findings_json", "type": "string", "default": "[]"},
        {"name": "sweep_modes", "type": "string", "default": "sast,secret,complexity,dead"},
        {"name": "severity_floor", "type": "string", "default": "low",
         "enum": ["low", "medium", "high", "critical"]},
        {"name": "fail_on", "type": "list"},
        {"name": "max_fix", "type": "integer", "default": 5},
        {"name": "max_findings", "type": "integer", "default": 60},
        {"name": "max_files", "type": "integer", "default": 60},
        {"name": "max_chars", "type": "integer", "default": 240},
        # per-lens knobs (current manifests, unchanged semantics)
        {"name": "format", "type": "string", "default": "auto"},
        {"name": "rules", "type": "string", "default": "[]"},
        {"name": "thresholds", "type": "string", "default": ""},
        {"name": "threshold", "type": "string", "default": ""},
        {"name": "scope_id", "type": "string", "default": "default"},
        {"name": "allow_globs", "type": "list"},
        {"name": "deny_globs", "type": "list"},
        {"name": "policy_json", "type": "string", "default": "{}"},
        {"name": "source_label", "type": "string", "default": ""},
        {"name": "min_severity", "type": "string", "default": "low"},
        {"name": "framework", "type": "string", "default": "auto"},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "required": True},
        {"name": "mode", "type": "string"},
        {"name": "findings", "type": "list"},
        {"name": "finding_count", "type": "integer"},
        {"name": "severity_counts", "type": "object"},
        {"name": "clean", "type": "boolean"},
        {"name": "backlog", "type": "list"},
        {"name": "top", "type": "list"},
        {"name": "duplicate_count", "type": "integer"},
        {"name": "focus_hint", "type": "string"},
        {"name": "scaffold_params", "type": "string"},
        {"name": "impact_params", "type": "string"},
        {"name": "clean_text", "type": "string"},
        {"name": "truncated", "type": "boolean"},
        {"name": "error", "type": "string"},
    ],
}
```

### 2.2 Severity normalization (binding)

Fixed 4-level scale `{critical, high, medium, low}` for every mode.
Alias folding (from `proposals/finding_triage/SPEC.md`):
`blocker/leak/secret` → `critical`; `error/high` → `high`;
`warning/medium` → `medium`; `info/low/note` → `low`.
Unknown severities default to `medium` with a `reason` — never a guessed
`critical`. `severity_floor` filters output; `fail_on` (list of levels)
drives the single `clean=false` verdict that replaces the 13 synonyms
(`ok/safe/clean/trustworthy/ready`).

### 2.3 Fix-backlog emit (binding)

`triage` mode (folded `finding_triage`): consumes `findings_json` (any mode's
rows or raw scanner shapes), dedupes on
`normalized(file) | normalized(symbol) | slug(message)`, scores
`priority = severity_weight × effort_factor`
(`{critical:16, high:8, medium:4, low:1}`, effort default `small`), emits
ranked `backlog` rows each with `reason` + `handler_hint` (fixed table:
leak → `notify`+`edit_plan`; sast/errors → `edit_plan`+`test_selector`;
complexity/clones/dead → `edit_plan`; deps → `web_search` verify;
diff/scope → narrow/revert), plus `top` (first `max_fix` rows), counts,
`clean`, and paste-ready `edit_plan` / `patch_apply` / `test_selector` /
`task_board` handoffs.
`sweep` mode: runs a caller-selected `sweep_modes` subset inline over the
same target and feeds the union straight into the triage ranker — one
execute returns the ranked backlog instead of N calls.

### 2.4 Per-mode user-visible capability (why not just a handoff sketch)

| Mode (folds) | Thing the agent could NOT do before |
|---|---|
| `lint` (lint_report) | Feed raw ruff/flake8/mypy/pylint output and get normalized findings with file:line focus the agent can open — external tool output becomes actionable without re-reading the log each turn |
| `sast` (sast_scan) | Get a structural security verdict (eval/shell/deserialize/SQL/crypto/…​) with a must-review list blocking commit — dangerous constructs no longer ship green |
| `secret` (secret_scan) | Get a pre-commit leak verdict with redacted evidence and a rotation hint — leaked keys are caught with the exact line, not found after push |
| `complexity` (complexity_audit) | Get ranked refactor hotspots with complexity/nesting numbers — tangled functions are named, not guessed |
| `clones` (dup_code_scan) | Get exact/near clone pairs with similarity scores — the same implementation written twice is found mechanically, so one copy stops drifting after a fix |
| `dead` (dead_symbol_scan) | Get unreferenced symbols with a safe-delete advisory — dead code is deleted with a risk label instead of surviving indefinitely |
| `imports` (dep_guard) | Get import-policy violations + cycles under the binding extension-only rule — forbidden cross-app imports fail a gate instead of passing every other check |
| `deps` (dependency_audit) | Get an offline dependency-hygiene verdict (unpinned/VCS/prerelease/license/risky) with verify hints — never a fabricated CVE, always a concrete check to run |
| `asserts` (assertion_audit) | Get a trust verdict on test quality (no-assert/placeholder/trivial/broad-raises) — green tests that assert nothing no longer pass the loop |
| `errors` (error_path_audit) | Get the untested-raise list with raises-case scaffolds — error handling stops shipping without branch coverage |
| `diff` (diff_review) | Get a pre-commit added-line verdict (debug/bare-except/TODO/dangerous-call) with a ready flag — the diff is gated before commit, not re-scanned by eye |
| `scope` (scope_guard) | Get an in/out-of-scope verdict per changed path against named globs — out-of-scope files are named for revert instead of slipping into the commit |
| `ingest` (prompt_injection_scan) | Get a safe/dirty verdict plus redacted `clean_text` safe to hand to research apps — untrusted fetched text becomes usable input instead of a quarantine guess |
| `triage` (finding_triage) | Turn the whole pile of scanner findings into ONE ranked fix backlog with handler routing — the agent stops fixing whichever finding it read last |
| `sweep` (new composition) | Get the ranked cross-scanner backlog from a single execute — no N-call fan-out plus manual triage step |

## 3. Deletion list

Delete these 13 app dirs on implementation (handler + manifest each):
`apps/lint_report/`, `apps/sast_scan/`, `apps/secret_scan/`,
`apps/complexity_audit/`, `apps/dup_code_scan/`, `apps/dead_symbol_scan/`,
`apps/dep_guard/`, `apps/dependency_audit/`, `apps/assertion_audit/`,
`apps/error_path_audit/`, `apps/diff_review/`, `apps/scope_guard/`,
`apps/prompt_injection_scan/`.
Single survivor: `apps/code_scan/` (`manifest.py` + `handler.py` per §2).

## 4. Migration notes

- Mark `proposals/finding_triage/SPEC.md` **superseded-by-merge**: fold its
  manifest sketch (§ manifest `triage|list|clear`, severity map, dedupe
  signature, priority formula, handler table) into `code_scan` `triage` mode.
  NEVER build `finding_triage` as a separate app.
- Remove the `finding_triage` entry from `queues/dev.md` (ideate/gate action
  at implementation time); the backlog it promised is delivered by
  `code_scan` `triage`/`sweep` modes.
- Existing cross-app handoffs that name deleted app_ids (`change_scorecard`
  extraction table, `test_scaffold`/`change_impact` hints, sim sections) must
  be re-pointed at `code_scan` mode params at implementation time.
- No `_lib` changes in this SPEC; if the implementer finds duplicated
  AST-walk / diff-parse / severity-fold code across modes, file
  `proposals/_lib-requests.md` (gate owns `_lib`).

## 5. Simulator checks (run at implementation time, agent.md binding)

Observe, don't assert — one smoke per bullet via `tests/sim_observe.py`
semantics (open → execute → READ full context):
1. Manifest parses (`check_manifest` clean); interface renders ≤50 lines.
2. One smoke per mode (15): `lint` on sample ruff text; `sast` on an
   `eval(` sample; `secret` on a fake key; `complexity` on a nested sample;
   `clones` on duplicated functions; `dead` on an unreferenced def;
   `imports` on a cross-app import; `deps` on unpinned requirements;
   `asserts` on an assert-less test; `errors` on a raise without a
   `pytest.raises` test; `diff` on a debug-print diff; `scope` on an
   out-of-glob path; `ingest` on an "ignore previous instructions" sample;
   `triage` on mixed findings_json; `sweep` on a small tree.
3. Handoff paste proof: paste `triage` top-row `edit_plan` hint and one
   `scaffold_params` into the target apps; both must `success=True`.
4. Severity proof: same unsafe line through `sast` + `diff` + `secret`
   dedupes to ONE `triage` row with the max severity and unioned sources.
5. Caps proof: oversized input sets `truncated=true`; path-guard denial
   (`/etc/passwd`) returns a clean `success=False` error; empty input is a
   clean error, never an empty pass.
