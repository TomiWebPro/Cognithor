# MERGE SPEC — `diagnose` cluster (B)

Status: proposed (merge plan only — NO code edits, NO new apps built).
Scope: 9 live apps + 2 queued proposals folded as modes.

## 1. Overlap table

All refs are `apps/<id>/manifest.py` + `apps/<id>/handler.py` (header
docstrings confirm the behavior).

| Apps (overlap group) | Duplicated behavior | File refs |
|---|---|---|
| test_report, failure_cluster, flaky_detector, regression_proof | All four consume the SAME shape: `test_report`-shaped rows `{name, status, reason?, snippet?}`. `failure_cluster` groups one run's failures; `flaky_detector` classifies per-test history across runs; `regression_proof` classifies before/after transitions. Three decoders/normalizers for one input shape | `apps/test_report/manifest.py`, `apps/failure_cluster/manifest.py`, `apps/flaky_detector/manifest.py`, `apps/regression_proof/manifest.py` |
| traceback_explain, bug_repro | Producer→consumer pair locked together: `traceback_explain` emits `{exception_type, message, frames}` + focus; `bug_repro` consumes exactly that shape (`traceback_json`) to build the repro sketch. Two tabs for one diagnosis→repro step | `apps/traceback_explain/manifest.py`, `apps/bug_repro/manifest.py` |
| failure_cluster, hypothesis_ranker (queued) | Both map failure evidence to cause categories: `failure_cluster` assigns a root-cause *category* per cluster; `hypothesis_ranker` scores a fixed cause-category table with matched signals. Grouping without ranking meets ranking without grouping — one cause-rank step | `apps/failure_cluster/manifest.py`, `proposals/hypothesis_ranker/SPEC.md` |
| flaky_detector, regression_proof | Same transition logic over test outcomes: flaky=`pass↔fail flips across N runs`, proof=`fail→pass / pass→fail / still-red` on a before/after pair. A flipping test and a fixed test are judged by two apps sharing one classifier core | `apps/flaky_detector/manifest.py`, `apps/regression_proof/manifest.py` |
| bug_repro, test_scaffold | Both emit inert test-shaped code with TODO placeholders: `bug_repro` `style=pytest` emits a `pytest.raises` sketch; `test_scaffold` emits `raises`-case skeletons. Same generator, different entry text | `apps/bug_repro/manifest.py` (`style` param), `apps/test_scaffold/manifest.py` (`cases` incl. `raises`) |
| test_coverage_map, test_selector, test_scaffold | The author/select/measure loop: `test_scaffold` authors skeletons, `test_selector` picks which tests to run for a change, `test_coverage_map` measures symbol→test references. All three emit handoffs to each other (`scaffold_params` ↔ `command_hint` ↔ `scaffold_params`) for one workflow | `apps/test_coverage_map/manifest.py`, `apps/test_selector/manifest.py`, `apps/test_scaffold/manifest.py` |
| failure_cluster, test_selector | `failure_cluster` emits `selector_hint` (member test names → `test_selector` params); `test_selector` maps paths → tests. Cluster→select is one re-run step split across two tabs | `apps/failure_cluster/manifest.py` (`selector_hint`), `apps/test_selector/manifest.py` |
| bisect_hint (queued) | Ranks git-log-shaped commits against a failure signature — the only "which commit broke it" lens. Has no live-app overlap (that IS the gap: agents blame the newest commit by default). Folded as a mode, not a 10th app | `proposals/bisect_hint/SPEC.md` |

## 2. Survivor design — one app: `diagnose`

One tab-state, offline, read-only app (never executes tests or code).
The `mode` param selects the step; every mode keeps its current
input/output contract (params/outputs below are the union of the existing
manifests). Extension-only: imports `core.app.app_manager.AppHandler` +
`apps/_lib.*` only; stdlib `json/re/collections/ast`; no file/shell/network
I/O beyond guarded reads; paths are data or path-guarded reads only.

### 2.1 Enriched manifest sketch

```python
MANIFEST = {
    "app_id": "diagnose",
    "name": "Diagnose",
    "description": (
        "Read-only unified failure-diagnosis loop for the coding loop: one "
        "mode param selects report/explain/repro/cluster/causes/blame/"
        "select/flaky/proof/coverage/scaffold steps over supplied test "
        "results, tracebacks, sources or commit lists; cause-rank mode scores "
        "competing hypotheses with discriminating tests, commit-blame mode "
        "ranks suspect commits, flaky modes separate flipping tests from "
        "real regressions. Stdlib, tab-state, no execution."
    ),
    "parameters": [
        {"name": "mode", "type": "string", "required": True, "enum": [
            "report", "explain", "repro", "cluster", "causes", "blame",
            "select", "flaky", "proof", "coverage", "scaffold"]},
        # shared transport
        {"name": "op", "type": "string", "default": "run"},
        {"name": "text", "type": "string", "default": ""},
        {"name": "path", "type": "string", "default": ""},
        {"name": "working_dir", "type": "string", "default": ""},
        {"name": "max_chars", "type": "integer", "default": 240},
        {"name": "max_rows", "type": "integer", "default": 30},
        {"name": "state_json", "type": "string", "default": ""},
        # report/cluster/flaky/proof inputs (one test-result shape)
        {"name": "failures_json", "type": "string", "default": "[]"},
        {"name": "runs", "type": "list"},
        {"name": "before_json", "type": "string", "default": "[]"},
        {"name": "after_json", "type": "string", "default": "[]"},
        {"name": "threshold", "type": "string", "default": "0.55"},
        {"name": "match_mode", "type": "string", "default": "normalized"},
        # explain/repro inputs
        {"name": "traceback_json", "type": "string", "default": ""},
        {"name": "source", "type": "string", "default": ""},
        {"name": "line", "type": "integer", "default": 0},
        {"name": "focus_index", "type": "integer", "default": -1},
        {"name": "style", "type": "string", "default": "bare"},
        # causes mode (folded hypothesis_ranker)
        {"name": "failure_json", "type": "string", "default": "[]"},
        {"name": "changes_json", "type": "string", "default": "[]"},
        {"name": "errorpaths_json", "type": "string", "default": "[]"},
        {"name": "callsites_json", "type": "string", "default": "[]"},
        {"name": "symptoms", "type": "string", "default": ""},
        # blame mode (folded bisect_hint)
        {"name": "commits", "type": "list"},
        {"name": "failure", "type": "dict"},
        {"name": "suspect_file", "type": "string", "default": ""},
        {"name": "suspect_symbol", "type": "string", "default": ""},
        {"name": "recency_weight", "type": "number", "default": 0.3},
        {"name": "top_k", "type": "integer", "default": 5},
        # select/coverage/scaffold inputs
        {"name": "paths", "type": "list"},
        {"name": "source_paths", "type": "string", "default": "*.py"},
        {"name": "test_paths", "type": "string",
         "default": "test_*.py,tests/**/*.py"},
        {"name": "code_json", "type": "string", "default": ""},
        {"name": "framework", "type": "string", "default": "pytest"},
        {"name": "cases", "type": "list"},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "required": True},
        {"name": "mode", "type": "string"},
        # shared verdict core
        {"name": "ok", "type": "boolean"},
        {"name": "verdict", "type": "string"},
        {"name": "counts", "type": "object"},
        {"name": "rows", "type": "list"},
        # report/explain/repro/cluster
        {"name": "failures", "type": "list"},
        {"name": "frames", "type": "list"},
        {"name": "focus", "type": "string"},
        {"name": "code", "type": "string"},
        {"name": "ready", "type": "boolean"},
        {"name": "clusters", "type": "list"},
        {"name": "distinct_causes", "type": "integer"},
        # causes + blame modes
        {"name": "hypotheses", "type": "list"},
        {"name": "top_cause", "type": "string"},
        {"name": "discriminating_test", "type": "string"},
        {"name": "candidates", "type": "list"},
        {"name": "top_commit", "type": "string"},
        {"name": "tie", "type": "boolean"},
        # select/flaky/proof/coverage/scaffold
        {"name": "command_hint", "type": "string"},
        {"name": "trustworthy_run", "type": "boolean"},
        {"name": "verified", "type": "boolean"},
        {"name": "coverage_pct", "type": "integer"},
        {"name": "untested", "type": "list"},
        {"name": "test_code", "type": "string"},
        {"name": "write_params", "type": "string"},
        {"name": "next_action", "type": "string"},
        {"name": "truncated", "type": "boolean"},
        {"name": "error", "type": "string"},
    ],
}
```

### 2.2 Cause-rank mode (folds `hypothesis_ranker`)

`causes` scores the fixed cause-category table
(import, attribute/None, type, assertion/logic, timeout/performance,
io/path/permission, dependency/version, syntax, data/schema, concurrency)
against `failure_json` + `traceback_json` + `changes_json` +
`errorpaths_json` + `callsites_json` + free-text `symptoms`, weighted by the
fixed source-reliability order (error-name/traceback > changed symbol >
call-site finding > free text). Emits capped ranked `hypotheses` with
`score`, `confidence`, matched `signals`, `reason`, `tie` flag, `top_cause`,
a `discriminating_test` per top hypothesis (the concrete check that would
tell the top two apart), and paste-ready `repro` / `select` params.
Named ranking sessions persist in this app's own tab (`op=list|clear`).

### 2.3 Commit-blame mode (folds `bisect_hint`)

`blame` scores a capped git-log-shaped commit list
(`{hash, date?, message, files?, author?}` — data only, never runs git)
against the failure signature (tokens + `suspect_file`/`suspect_symbol`)
by token overlap + path/symbol match + configurable `recency_weight`.
Emits capped ranked `candidates` with matched signals, `tie` flag,
`top_commit`, and paste-ready `git.diff` / `repro` / `select` params.
Commit hashes, files and messages are data only.

### 2.4 Flaky modes (folds `flaky_detector` + `regression_proof`)

`flaky` classifies per-test history across capped runs
(`flaky/deterministic_fail/new_fail/intermittent_error/stable_pass`) with
`trustworthy_run`; `proof` classifies before/after transitions
(`regression_proven/already_green/still_red/regressed/new_pass`) with
`verified`. Both share one outcome-transition core and one
test-name matcher (`match_mode=exact|normalized`); a flipping test is never
reported as a fix verification and a `fail→pass` with no `still_red` is
never reported as flaky.

### 2.5 Per-mode user-visible capability (why not just a handoff sketch)

| Mode (folds) | Thing the agent could NOT do before |
|---|---|
| `report` (test_report) | Turn a raw pytest/unittest log into counts + named failing rows with an ok flag — the red log becomes a citable result instead of scrollback re-read every turn |
| `explain` (traceback_explain) | Turn a traceback into ordered frames with the focused file:line and its source line — the agent opens the exact line instead of eyeballing the stack |
| `repro` (bug_repro) | Turn a traceback + source into an inert runnable snippet with inferred stubs and a needs list — the failure becomes re-runnable in `python_sandbox` instead of re-derived setup each turn |
| `cluster` (failure_cluster) | Turn N failures into K distinct-cause groups with a representative each — 20 red tests become e.g. 3 causes, so the agent fixes causes not symptoms |
| `causes` (hypothesis_ranker) | Get RANKED competing root-cause hypotheses with matched evidence and a discriminating next test — the agent stops fixing the first plausible cause and runs the check that tells two causes apart |
| `blame` (bisect_hint) | Get a ranked shortlist of suspect commits with matched signals and exact `git diff` params — the agent inspects the 3–5 likely culprits instead of blaming the newest commit |
| `select` (test_selector) | Turn changed paths into the minimal candidate test list with a ready pytest command — the agent runs affected tests, not the whole suite or a guessed file |
| `flaky` (flaky_detector) | Tell a flipping test from a real regression across runs with a re-run hint — lucky greens stop getting committed |
| `proof` (regression_proof) | Get a fail→pass verification with a regressions check before committing — the fix is proven, not assumed |
| `coverage` (test_coverage_map) | Get the untested-symbol list with coverage_pct — the agent sees exactly which symbols lack any test reference |
| `scaffold` (test_scaffold) | Turn a symbol/signature into inert pytest/unittest skeletons with a write hint — new tests start from structure, not a blank file |

## 3. Deletion list

Delete these 9 app dirs on implementation (handler + manifest each):
`apps/failure_cluster/`, `apps/bug_repro/`, `apps/traceback_explain/`,
`apps/test_report/`, `apps/test_selector/`, `apps/flaky_detector/`,
`apps/regression_proof/`, `apps/test_coverage_map/`,
`apps/test_scaffold/`.
Single survivor: `apps/diagnose/` (`manifest.py` + `handler.py` per §2).

## 4. Migration notes

- Mark `proposals/hypothesis_ranker/SPEC.md` **superseded-by-merge**: fold
  its cause-category table, signal keywords, source-reliability order,
  discriminating-test emit and handoff set into `diagnose` `causes` mode.
  NEVER build `hypothesis_ranker` as a separate app.
- Mark `proposals/bisect_hint/SPEC.md` **superseded-by-merge**: fold its
  token-overlap + path-match + recency scoring, `tie` flag and git handoffs
  into `diagnose` `blame` mode. NEVER build `bisect_hint` as a separate app.
- Remove the `hypothesis_ranker` and `bisect_hint` entries from
  `queues/dev.md` (ideate/gate action at implementation time); their value
  is delivered by `diagnose` `causes`/`blame` modes.
- Existing handoff params that name deleted app_ids (`failure_cluster`
  repro/explain/selector hints, `bug_repro` sandbox/scaffold hints,
  `flaky_detector` select/diagnose params, `regression_proof` next_action,
  `test_coverage_map`/`assertion_audit` scaffold params) must be re-pointed
  at `diagnose` mode params at implementation time.
- No `_lib` changes in this SPEC; if the implementer finds a shared
  test-result decoder or transition classifier across modes, file
  `proposals/_lib-requests.md` (gate owns `_lib`).

## 5. Simulator checks (run at implementation time, agent.md binding)

Observe, don't assert — one smoke per bullet via `tests/sim_observe.py`
semantics (open → execute → READ full context):
1. Manifest parses (`check_manifest` clean); interface renders ≤50 lines.
2. One smoke per mode (11): `report` on a failing pytest log; `explain` on
   a 2-frame traceback; `repro` on that traceback + inline source (paste the
   snippet into `python_sandbox` — must reproduce the error, hand-off
   proof); `cluster` on 3 near-duplicate failures (1 cluster);
   `causes` on failure+traceback+symptoms (ranked hypotheses + `top_cause`);
   `blame` on a 3-commit log + suspect file (ranked `candidates`);
   `select` on a changed path (candidate tests + command);
   `flaky` on pass/fail/pass runs (flaky verdict, `trustworthy_run=false`);
   `proof` on a fail→pass pair (`verified=true`); `coverage` on a
   source+test pair (pct + untested list); `scaffold` on one signature
   (inert code + `write_params`).
3. Chain proof: `report` → `cluster` → `causes` → `repro` pastes must all
   `success=True` using only the previous mode's outputs (no hand-written
   JSON).
4. Flaky/proof separation proof: pass/fail/pass history reports `flaky`,
   never `verified`; fail→pass with no still-red reports `verified=true`,
   never `flaky`.
5. Caps proof: oversized input sets `truncated=true`; path-guard denial
   (`/etc/passwd`) returns a clean `success=False` error; empty input is a
   clean error, never an empty pass.
