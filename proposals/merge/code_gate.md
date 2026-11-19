# MERGE SPEC — `code_scan` cluster, SPLIT B (`code_gate` survivor)

Status: IMPLEMENTED — survivor `apps/code_gate/` built (7 modes
asserts/errors/diff/scope/ingest/triage/sweep over one severity scale + one
triage ranker); folded `assertion_audit` / `error_path_audit` / `diff_review` /
`scope_guard` / `prompt_injection_scan` deleted. Bloat gate PASS; simulator
smoke per mode observed in `tests/sim_observe.py`.
SPLIT B of the original 15-mode `code_scan` cluster SPEC (split 2026-11-19:
the original sketch exceeded bloat budgets — 15 modes > 8, 26 params > 14,
handler > 900 LOC estimated). The static-analysis half of the original
cluster is SPLIT A: `proposals/merge/code_scan.md` (survivor `apps/code_scan/`,
modes `lint|sast|secret|complexity|clones|dead|imports|deps`). Do NOT
implement this file together with SPLIT A — each split is an independent SPEC
with its own survivor, deletion list and commit.
Scope: 5 live apps + 1 queued proposal folded as modes of ONE survivor
`apps/code_gate/`.

## 1. Overlap table

All refs are `apps/<id>/manifest.py` + `apps/<id>/handler.py` (header
docstrings confirm the behavior; original overlap rows from the superseded
15-mode SPEC, rows 1/3/4/5/10).

| Apps (overlap group) | Duplicated behavior | File refs |
|---|---|---|
| diff_review, scope_guard | Both parse the same input — a unified diff (`text` or path-guarded `path`) — and emit per-path findings + a `focus_hint`. `scope_guard` classifies *which paths* are in scope; `diff_review` scans *added lines* for smells. One diff-parse front end serves both | `apps/diff_review/manifest.py`, `apps/scope_guard/manifest.py` |
| assertion_audit, error_path_audit | Both emit ready-to-paste `test_scaffold` raises-case params for the same gap (weak test ↔ untested error path); both join test files to source symbols by name | `apps/assertion_audit/manifest.py` (`scaffold_params`), `apps/error_path_audit/manifest.py` (`scaffold_params`) |
| lint_report, sast_scan, secret_scan, complexity_audit, dup_code_scan, dead_symbol_scan, dep_guard, diff_review, scope_guard, prompt_injection_scan, assertion_audit, error_path_audit | Every app emits its own boolean gate verdict under a different name (`ok`, `safe`, `clean`, `trustworthy`, `ready`) on a different severity scale. No two verdicts are comparable, so the agent re-prioritizes by eye every turn | all 12 `apps/<id>/manifest.py` outputs (SPLIT A's 8 + SPLIT B's 5, incl. `prompt_injection_scan`) |
| finding_triage (queued, `proposals/finding_triage/SPEC.md`) | Normalizes severity across scanners, dedupes by `(file, symbol, message)` signature, ranks by `severity × effort` into a fix backlog with per-finding `handler_hint`. This is the missing triage step for ALL of the above — folded as a mode, not a 14th app | `proposals/finding_triage/SPEC.md` |
| prompt_injection_scan + diff_review | Both scrub/verdict untrusted text: `ingest` redacts to `clean_text`; `diff` gates added lines before commit — the same "is this safe to pass onward?" question over different payloads | `apps/prompt_injection_scan/manifest.py`, `apps/diff_review/manifest.py` |

## 2. Survivor design — one app: `code_gate` (SPLIT B)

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
    "app_id": "code_gate",
    "name": "Code Gate",
    "description": (
        "Read-only pre/post-commit + fix-loop gate: one mode param selects "
        "asserts/errors/diff/scope/ingest/triage/sweep lenses over guarded "
        "tests, diffs, text or findings; every finding is severity-normalized "
        "to a fixed critical/high/medium/low scale, triage/sweep modes emit a "
        "ranked fix backlog with handler hints. Stdlib, tab-state, no I/O."
    ),
    "parameters": [
        {"name": "mode", "type": "string", "required": True, "enum": [
            "asserts", "errors", "diff", "scope", "ingest", "triage",
            "sweep"]},
        # shared transport (all modes)
        {"name": "op", "type": "string", "default": "run",
         "enum": ["run", "list", "clear"]},
        {"name": "text", "type": "string", "default": ""},
        {"name": "path", "type": "string", "default": ""},
        {"name": "paths", "type": "string", "default": ""},
        {"name": "working_dir", "type": "string", "default": ""},
        {"name": "max_findings", "type": "integer", "default": 60},
        {"name": "max_chars", "type": "integer", "default": 240},
        {"name": "severity_floor", "type": "string", "default": "low",
         "enum": ["low", "medium", "high", "critical"]},
        {"name": "fail_on", "type": "list"},
        # triage/sweep state + ranker knobs
        {"name": "findings_json", "type": "string", "default": "[]"},
        {"name": "sweep_modes", "type": "string",
         "default": "asserts,errors,diff,scope,ingest"},
        {"name": "max_fix", "type": "integer", "default": 5},
        # per-lens knobs (consolidated; unchanged semantics, JSON-encoded)
        {"name": "rules", "type": "string", "default": "{}"},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "required": True},
        {"name": "mode", "type": "string"},
        {"name": "clean", "type": "boolean"},
        {"name": "ready", "type": "boolean"},
        {"name": "findings", "type": "list"},
        {"name": "finding_count", "type": "integer"},
        {"name": "severity_counts", "type": "object"},
        {"name": "backlog", "type": "list"},
        {"name": "top", "type": "list"},
        {"name": "focus_hint", "type": "string"},
        {"name": "scaffold_params", "type": "string"},
        {"name": "impact_params", "type": "string"},
        {"name": "clean_text", "type": "string"},
        {"name": "truncated", "type": "boolean"},
        {"name": "error", "type": "string"},
    ],
}
```

Budget accounting (binding, mirrors `scripts/bloat_check.py`):
modes = `len(mode.enum)` = **7 ≤ 8**; params = **14 ≤ 14**; handler target
**< 900 LOC** (one diff-parse front end + one triage ranker core, no
per-mode re-implemented walkers); interface ≤ **50 lines per mode** via
`apps/_lib/interface` (`_INTERFACE_MAX_LINES=50`, one compact line per
output); no third-party imports (stdlib + `requirements.txt` only);
deletions **5 ≥ 2**, catalog net **5 deleted − 1 created = 4 ≥ 1**.

### 2.2 Fix-backlog emit (binding)

`triage` mode (folded `finding_triage`): consumes `findings_json` (any
scanner's rows or raw shapes), dedupes on
`normalized(file) | normalized(symbol) | slug(message)`, scores
`priority = severity_weight × effort_factor`
(`{critical:16, high:8, medium:4, low:1}`, effort default `small`), emits
ranked `backlog` rows each with `reason` + `handler_hint` (fixed table:
leak → `notify`+`edit_plan`; asserts/errors → `edit_plan`+`test_selector`;
diff/scope → narrow/revert), plus `top` (first `max_fix` rows), counts,
`clean`, and paste-ready `edit_plan` / `patch_apply` / `test_selector` /
`task_board` handoffs.
`sweep` mode: runs a caller-selected `sweep_modes` subset inline over the
same target and feeds the union straight into the triage ranker — one
execute returns the ranked backlog instead of N calls.

### 2.3 Severity normalization (binding)

Identical fold to SPLIT A §2.2 — one fixed 4-level scale
`{critical, high, medium, low}`, same alias table
(`blocker/leak/secret → critical; error/high → high; warning/medium →
medium; info/low/note → low`), unknown → `medium` with `reason`, never a
guessed `critical`. `severity_floor` filters; `fail_on` drives `clean=false`.

### 2.4 Per-mode user-visible capability (why not just a handoff sketch)

| Mode (folds) | Thing the agent could NOT do before |
|---|---|
| `asserts` (assertion_audit) | Get a trust verdict on test quality (no-assert/placeholder/trivial/broad-raises) — green tests that assert nothing no longer pass the loop |
| `errors` (error_path_audit) | Get the untested-raise list with raises-case scaffolds — error handling stops shipping without branch coverage |
| `diff` (diff_review) | Get a pre-commit added-line verdict (debug/bare-except/TODO/dangerous-call) with a ready flag — the diff is gated before commit, not re-scanned by eye |
| `scope` (scope_guard) | Get an in/out-of-scope verdict per changed path against named globs — out-of-scope files are named for revert instead of slipping into the commit |
| `ingest` (prompt_injection_scan) | Get a safe/dirty verdict plus redacted `clean_text` safe to hand to research apps — untrusted fetched text becomes usable input instead of a quarantine guess |
| `triage` (finding_triage) | Turn the whole pile of scanner findings into ONE ranked fix backlog with handler routing — the agent stops fixing whichever finding it read last |
| `sweep` (new composition) | Get the ranked cross-scanner backlog from a single execute — no N-call fan-out plus manual triage step |

## 3. Deletion list

Delete these 5 app dirs on implementation (handler + manifest each):
`apps/assertion_audit/`, `apps/error_path_audit/`, `apps/diff_review/`,
`apps/scope_guard/`, `apps/prompt_injection_scan/`.
Single survivor: `apps/code_gate/` (`manifest.py` + `handler.py` per §2).

## 4. Migration notes

- SPLIT of the superseded 15-mode `proposals/merge/code_scan.md` (original
  sketch exceeded bloat budgets). The static-analysis half folds under SPLIT A
  `proposals/merge/code_scan.md` — `lint/sast/secret/complexity/clones/dead/
  imports/deps`; do not re-add those as modes here.
- Mark `proposals/finding_triage/SPEC.md` **superseded-by-merge**: fold its
  manifest sketch (§ manifest `triage|list|clear`, severity map, dedupe
  signature, priority formula, handler table) into `code_gate` `triage` mode.
  NEVER build `finding_triage` as a separate app.
- Remove the `finding_triage` entry from `queues/dev.md` (ideate/gate action
  at implementation time); the backlog it promised is delivered by
  `code_gate` `triage`/`sweep` modes.
- Existing cross-app handoffs that name deleted app_ids (`test_scaffold` /
  `change_impact` hints, sim sections) must be re-pointed at `code_gate` mode
  params at implementation time.
- No `_lib` changes in this SPEC; if the implementer finds duplicated
  diff-parse / severity-fold code across modes, file
  `proposals/_lib-requests.md` (gate owns `_lib`).

## 5. Simulator checks (run at implementation time, agent.md binding)

Observe, don't assert — one smoke per bullet via `tests/sim_observe.py`
semantics (open → execute → READ full context):
1. Manifest parses (`check_manifest` clean); interface renders ≤50 lines.
2. One smoke per mode (7): `asserts` on an assert-less test; `errors` on a
   raise without a `pytest.raises` test; `diff` on a debug-print diff;
   `scope` on an out-of-glob path; `ingest` on an "ignore previous
   instructions" sample; `triage` on mixed findings_json; `sweep` on a small
   tree.
3. Handoff paste proof: paste `triage` top-row `edit_plan` hint and one
   `scaffold_params` into the target apps; both must `success=True`.
4. Severity proof: the same unsafe line through `diff` + `ingest` dedupes to
   ONE `triage` row with the max severity and unioned sources.
5. Caps proof: oversized input sets `truncated=true`; path-guard denial
   (`/etc/passwd`) returns a clean `success=False` error; empty input is a
   clean error, never an empty pass.