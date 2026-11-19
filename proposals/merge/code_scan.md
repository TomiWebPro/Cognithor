# MERGE SPEC — `code_scan` cluster, SPLIT A (`code_scan` survivor)

Status: IMPLEMENTED — survivor `apps/code_scan/` built (8 modes
lint/sast/secret/complexity/clones/dead/imports/deps over one severity scale);
folded `lint_report` / `sast_scan` / `secret_scan` / `complexity_audit` /
`dup_code_scan` / `dead_symbol_scan` / `dep_guard` / `dependency_audit` deleted.
Bloat gate PASS (modes 8<=8, params 14<=14, handler 880<=900 LOC, stdlib-only,
deleted 8>=2, net -8>=1); simulator smoke per mode observed in
`tests/sim_observe.py`.
SPLIT A of the original 15-mode `code_scan` cluster SPEC (split 2026-11-19:
the original sketch exceeded bloat budgets — 15 modes > 8, 26 params > 14,
handler > 900 LOC estimated). The gate/triage half of the original cluster is
SPLIT B: `proposals/merge/code_gate.md` (survivor `apps/code_gate/`, modes
`asserts|errors|diff|scope|ingest|triage|sweep`). Do NOT implement this file
together with SPLIT B — each split is an independent SPEC with its own
survivor, deletion list and commit.
Scope: 8 live apps folded as modes of ONE survivor `apps/code_scan/`.

## 1. Overlap table

All refs are `apps/<id>/manifest.py` + `apps/<id>/handler.py` (header
docstrings confirm the behavior; original overlap rows from the superseded
15-mode SPEC, rows 1/3/4/5/6/7/8).

| Apps (overlap group) | Duplicated behavior | File refs |
|---|---|---|
| sast_scan, complexity_audit, dup_code_scan, dead_symbol_scan, dep_guard | Same engine shape: parse bounded `.py` (path-guarded files or inline sources) with `ast`, never execute; capped rows + counts + boolean gate flag + `max_files/max_rows/max_chars` caps + syntax-error `skipped` rows | `apps/sast_scan/manifest.py`, `apps/complexity_audit/manifest.py`, `apps/dup_code_scan/manifest.py`, `apps/dead_symbol_scan/manifest.py`, `apps/dep_guard/manifest.py` |
| lint_report, secret_scan | Scan bounded text (inline `text` or path-guarded `path`) with fixed regex/table rules; capped `{line, rule, severity, snippet}` findings + boolean flag (`ok` / `ok`) | `apps/lint_report/manifest.py`, `apps/secret_scan/manifest.py` |
| sast_scan, secret_scan | Same unsafe-line triple flagged 2×: `eval/exec/shell` by the sast AST table and (for embedded keys) secret regexes — one unsafe line reported twice with incomparable severities | `apps/sast_scan/manifest.py` (`eval_exec`, `shell_true` rules), `apps/secret_scan/manifest.py` |
| dep_guard, dependency_audit | Adjacent lenses on "are my dependencies/imports allowed?": import-policy + cycles vs manifest hygiene (unpinned/VCS/prerelease/license/risky names). Both emit advisory findings + verify/params hints, never a fabricated CVE | `apps/dep_guard/manifest.py`, `apps/dependency_audit/manifest.py` |
| lint_report, dead_symbol_scan | Same unused-symbol finding counted twice (linter `F841`/pyflakes output vs AST zero-reference rows) | `apps/lint_report/manifest.py`, `apps/dead_symbol_scan/manifest.py` |
| sast_scan, complexity_audit, dup_code_scan, dead_symbol_scan | All four emit ready-to-paste `change_impact` params for the same top hotspot/symbol — four tabs handing the same next step | `apps/sast_scan/manifest.py` (`impact_hint`), `apps/complexity_audit/manifest.py` (`top_hint`), `apps/dup_code_scan/manifest.py` (`impact_hint`), `apps/dead_symbol_scan/manifest.py` (`impact_params`) |
| lint_report, sast_scan, secret_scan, complexity_audit, dup_code_scan, dead_symbol_scan, dep_guard, dependency_audit | Every app emits its own boolean gate verdict under a different name (`ok`, `safe`, `clean`, `trustworthy`) on a different severity scale (`error/warning/info` vs `high/medium/low` vs `critical/high/medium/low` vs boolean). No two verdicts are comparable | all 8 `apps/<id>/manifest.py` outputs |

## 2. Survivor design — one app: `code_scan` (SPLIT A)

One tab-state, offline, read-only app. The `mode` param selects the lens;
every mode keeps its current input/output contract (params/outputs below are
the union of the existing manifests, namespaced per mode where they clash,
consolidated to ≤14 params). Extension-only: imports
`core.app.app_manager.AppHandler` + `apps/_lib.*` only; stdlib
`ast/json/re/collections`; no execution, no writes, no network; paths are
path-guarded reads only (`apps/_lib/path_guard`).

### 2.1 Enriched manifest sketch

```python
MANIFEST = {
    "app_id": "code_scan",
    "name": "Code Scan",
    "description": (
        "Read-only unified static-analysis gate over code, diffs or text: one "
        "mode param selects lint/sast/secret/complexity/clones/dead/imports/"
        "deps lenses over path-guarded code or inline sources; every finding "
        "is severity-normalized to a fixed critical/high/medium/low scale "
        "and every mode emits one clean flag. Stdlib, tab-state, no I/O."
    ),
    "parameters": [
        {"name": "mode", "type": "string", "required": True, "enum": [
            "lint", "sast", "secret", "complexity", "clones", "dead",
            "imports", "deps"]},
        # shared transport (all modes)
        {"name": "op", "type": "string", "default": "run",
         "enum": ["run", "list", "clear"]},
        {"name": "text", "type": "string", "default": ""},
        {"name": "path", "type": "string", "default": ""},
        {"name": "paths", "type": "string", "default": ""},
        {"name": "sources_json", "type": "string", "default": "[]"},
        {"name": "working_dir", "type": "string", "default": ""},
        {"name": "max_files", "type": "integer", "default": 60},
        {"name": "max_chars", "type": "integer", "default": 240},
        {"name": "max_findings", "type": "integer", "default": 60},
        {"name": "severity_floor", "type": "string", "default": "low",
         "enum": ["low", "medium", "high", "critical"]},
        # per-lens knobs (consolidated; unchanged semantics, JSON-encoded)
        {"name": "fail_on", "type": "list"},
        {"name": "rules", "type": "string", "default": "[]"},
        {"name": "thresholds", "type": "string", "default": "{}"},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "required": True},
        {"name": "mode", "type": "string"},
        {"name": "clean", "type": "boolean"},
        {"name": "findings", "type": "list"},
        {"name": "finding_count", "type": "integer"},
        {"name": "severity_counts", "type": "object"},
        {"name": "files_scanned", "type": "integer"},
        {"name": "skipped", "type": "list"},
        {"name": "top", "type": "list"},
        {"name": "focus_hint", "type": "string"},
        {"name": "impact_params", "type": "string"},
        {"name": "verify_hint", "type": "string"},
        {"name": "truncated", "type": "boolean"},
        {"name": "error", "type": "string"},
    ],
}
```

Budget accounting (binding, mirrors `scripts/bloat_check.py`):
modes = `len(mode.enum)` = **8 ≤ 8**; params = **14 ≤ 14**; handler target
**< 900 LOC** (one focused AST/table engine core, no per-mode re-implemented
walkers); interface ≤ **50 lines per mode** via `apps/_lib/interface`
(`_INTERFACE_MAX_LINES=50`, one compact line per output); no third-party
imports (stdlib + `requirements.txt` only); deletions **8 ≥ 2**, catalog net
**8 deleted − 1 created = 7 ≥ 1**.

### 2.2 Severity normalization (binding)

Fixed 4-level scale `{critical, high, medium, low}` for every mode.
Alias folding (from the superseded SPLIT spec and
`proposals/finding_triage/SPEC.md`): `blocker/leak/secret` → `critical`;
`error/high` → `high`; `warning/medium` → `medium`; `info/low/note` → `low`.
Unknown severities default to `medium` with a `reason` — never a guessed
`critical`. `severity_floor` filters output; `fail_on` (list of levels)
drives the single `clean=false` verdict that replaces the 8 synonyms
(`ok/safe/clean/trustworthy`).

### 2.3 Per-mode user-visible capability (why not just a handoff sketch)

| Mode (folds) | Thing the agent could NOT do before |
|---|---|
| `lint` (lint_report) | Feed raw ruff/flake8/mypy/pylint output and get normalized findings with file:line focus the agent can open — external tool output becomes actionable without re-reading the log each turn |
| `sast` (sast_scan) | Get a structural security verdict (eval/shell/deserialize/SQL/crypto/…) with a must-review list blocking commit — dangerous constructs no longer ship green |
| `secret` (secret_scan) | Get a pre-commit leak verdict with redacted evidence and a rotation hint — leaked keys are caught with the exact line, not found after push |
| `complexity` (complexity_audit) | Get ranked refactor hotspots with complexity/nesting numbers — tangled functions are named, not guessed |
| `clones` (dup_code_scan) | Get exact/near clone pairs with similarity scores — the same implementation written twice is found mechanically, so one copy stops drifting after a fix |
| `dead` (dead_symbol_scan) | Get unreferenced symbols with a safe-delete advisory — dead code is deleted with a risk label instead of surviving indefinitely |
| `imports` (dep_guard) | Get import-policy violations + cycles under the binding extension-only rule — forbidden cross-app imports fail a gate instead of passing every other check |
| `deps` (dependency_audit) | Get an offline dependency-hygiene verdict (unpinned/VCS/prerelease/license/risky) with verify hints — never a fabricated CVE, always a concrete check to run |

## 3. Deletion list

Delete these 8 app dirs on implementation (handler + manifest each):
`apps/lint_report/`, `apps/sast_scan/`, `apps/secret_scan/`,
`apps/complexity_audit/`, `apps/dup_code_scan/`, `apps/dead_symbol_scan/`,
`apps/dep_guard/`, `apps/dependency_audit/`.
Single survivor: `apps/code_scan/` (`manifest.py` + `handler.py` per §2).

## 4. Migration notes

- SPLIT of the superseded 15-mode `proposals/merge/code_scan.md` (original
  sketch exceeded bloat budgets). The gate half folds under SPLIT B
  `proposals/merge/code_gate.md` — `asserts/errors/diff/scope/ingest/triage/
  sweep`; do not re-add those as modes here.
- `proposals/finding_triage/SPEC.md` is folded by SPLIT B (`triage`/`sweep`
  modes), NOT here; do not build it as a separate app.
- Existing cross-app handoffs that name deleted app_ids (`change_scorecard`
  extraction table, `test_scaffold`/`change_impact` hints, sim sections) must
  be re-pointed at `code_scan` mode params at implementation time.
- No `_lib` changes in this SPEC; if the implementer finds duplicated
  AST-walk / severity-fold code across modes, file
  `proposals/_lib-requests.md` (gate owns `_lib`).

## 5. Simulator checks (run at implementation time, agent.md binding)

Observe, don't assert — one smoke per bullet via `tests/sim_observe.py`
semantics (open → execute → READ full context):
1. Manifest parses (`check_manifest` clean); interface renders ≤50 lines.
2. One smoke per mode (8): `lint` on sample ruff text; `sast` on an
   `eval(` sample; `secret` on a fake key; `complexity` on a nested sample;
   `clones` on duplicated functions; `dead` on an unreferenced def;
   `imports` on a cross-app import; `deps` on unpinned requirements.
3. Severity proof: the same unsafe line through `sast` + `secret` yields one
   normalized `critical` finding with unioned sources — never two
   incomparable verdicts.
4. Caps proof: oversized input sets `truncated=true`; path-guard denial
   (`/etc/passwd`) returns a clean `success=False` error; empty input is a
   clean error, never an empty pass.