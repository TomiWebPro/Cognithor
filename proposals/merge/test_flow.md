# MERGE SPEC — `diagnose` cluster, SPLIT B (`test_flow` survivor)

Status: proposed (merge plan only — NO code edits, NO new apps built).
SPLIT B of the original 11-mode `diagnose` cluster SPEC (split 2026-11-19:
the original sketch exceeded bloat budgets — 11 modes > 8, 36 params > 14,
handler > 900 LOC estimated). The failure-diagnosis half of the original
cluster is SPLIT A: `proposals/merge/diagnose.md` (survivor `apps/diagnose/`,
modes `report|explain|repro|cluster|causes|blame`). Do NOT implement this
file together with SPLIT A — each split is an independent SPEC with its own
survivor, deletion list and commit.
Scope: 5 live apps folded as modes of ONE survivor `apps/test_flow/`.

## 1. Overlap table

All refs are `apps/<id>/manifest.py` + `apps/<id>/handler.py` (header
docstrings confirm the behavior; original overlap rows from the superseded
11-mode SPEC, rows 4/7 + the author/select/measure loop).

| Apps (overlap group) | Duplicated behavior | File refs |
|---|---|---|
| test_coverage_map, test_selector, test_scaffold | The author/select/measure loop: `test_scaffold` authors skeletons, `test_selector` picks which tests to run for a change, `test_coverage_map` measures symbol→test references. All three emit handoffs to each other (`scaffold_params` ↔ `command_hint` ↔ `scaffold_params`) for one workflow | `apps/test_coverage_map/manifest.py`, `apps/test_selector/manifest.py`, `apps/test_scaffold/manifest.py` |
| flaky_detector, regression_proof | Same transition logic over test outcomes: flaky=`pass↔fail flips across N runs`, proof=`fail→pass / pass→fail / still-red` on a before/after pair. A flipping test and a fixed test are judged by two apps sharing one classifier core | `apps/flaky_detector/manifest.py`, `apps/regression_proof/manifest.py` |
| test_scaffold, bug_repro (SPLIT A) | Both emit inert test-shaped code with TODO placeholders: `bug_repro` `style=pytest` emits a `pytest.raises` sketch; `test_scaffold` emits `raises`-case skeletons. Same generator, different entry text | `apps/test_scaffold/manifest.py` (`cases` incl. `raises`), `apps/bug_repro/manifest.py` (`style` param) |
| failure_cluster (SPLIT A), test_selector | `failure_cluster` emits `selector_hint` (member test names → `test_selector` params); `test_selector` maps paths → tests. Cluster→select is one re-run step split across two tabs | `apps/failure_cluster/manifest.py` (`selector_hint`), `apps/test_selector/manifest.py` |
| all 5 modes | Every app emits its own verdict under a different name (`ready`, `trustworthy_run`, `verified`, `coverage_pct`, `next_action`) on incomparable scales. No single "which tests / is the fix proven / what is untested" answer exists, so the agent opens 3–5 tabs and re-combines verdicts by eye | all 5 `apps/<id>/manifest.py` outputs |

## 2. Survivor design — one app: `test_flow` (SPLIT B)

One tab-state, offline, read-only app (never executes tests or code).
The `mode` param selects the step; every mode keeps its current
input/output contract (params/outputs below are the union of the existing
manifests, namespaced per mode where they clash, consolidated to ≤14 params).
Extension-only: imports `core.app.app_manager.AppHandler` + `apps/_lib.*`
only; stdlib `json/re/collections`; no execution, no writes, no network.
Modes are stateless diagrammatic lenses over explicit JSON; optional
`state_json` seeds/transplants coverage/scaffold snapshots for the offline
path.

### 2.1 Enriched manifest sketch

```python
MANIFEST = {
    "app_id": "test_flow",
    "name": "Test Flow",
    "description": (
        "Read-only test-workflow loop for the coding loop: one mode param "
        "selects select/flaky/proof/coverage/scaffold steps over changed "
        "paths, outcome histories, sources or signatures; flaky separates "
        "flipping tests from real regressions, proof verifies fail→pass "
        "before commit, coverage names untested symbols. Stdlib, tab-state, "
        "no execution."
    ),
    "parameters": [
        {"name": "mode", "type": "string", "required": True, "enum": [
            "select", "flaky", "proof", "coverage", "scaffold"]},
        {"name": "op", "type": "string", "default": "run",
         "enum": ["run", "list", "clear"]},
        {"name": "state_json", "type": "string", "default": ""},
        {"name": "max_rows", "type": "integer", "default": 30},
        {"name": "max_chars", "type": "integer", "default": 240},
        # select + coverage (changed/source paths and test inventory)
        {"name": "paths_json", "type": "string", "default": "[]"},
        {"name": "tests_json", "type": "string", "default": "[]"},
        # flaky + proof (one outcome-sequence shape)
        {"name": "history_json", "type": "string", "default": "[]"},
        # coverage + scaffold (source/test code, case specs)
        {"name": "code_json", "type": "string", "default": ""},
        {"name": "cases_json", "type": "string", "default": "[]"},
        # consolidated per-mode knobs (JSON-encoded; unchanged semantics)
        {"name": "opts_json", "type": "string", "default": "{}"},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "required": True},
        {"name": "mode", "type": "string"},
        {"name": "ok", "type": "boolean"},
        {"name": "verdict", "type": "string"},
        {"name": "counts", "type": "object"},
        {"name": "rows", "type": "list"},
        {"name": "command_hint", "type": "string"},
        {"name": "test_candidates", "type": "list"},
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

Budget accounting (binding, mirrors `scripts/bloat_check.py`):
modes = `len(mode.enum)` = **5 ≤ 8**; params = **11 ≤ 14**; handler target
**< 900 LOC** (one shared outcome-transition classifier + one token-match
core, no per-mode re-implemented walkers); interface ≤ **50 lines per mode**
via `apps/_lib/interface` (`_INTERFACE_MAX_LINES=50`, one compact line per
output); no third-party imports (stdlib + `requirements.txt` only);
deletions **5 ≥ 2**, catalog net **5 deleted − 1 created = 4 ≥ 1**.

`opts_json` consolidates the original per-mode knobs unchanged: `threshold`,
`match_mode` (`exact|normalized`), `framework` (`pytest|unittest`),
`source_paths`, `test_paths`, and the handoff/app hints. `history_json`
carries either capped per-test run outcomes (`flaky`) or a before/after pair
(`proof`) in one shape.

### 2.2 Flaky modes (folds `flaky_detector` + `regression_proof`)

`flaky` classifies per-test history across capped runs
(`flaky/deterministic_fail/new_fail/intermittent_error/stable_pass`) with
`trustworthy_run`; `proof` classifies before/after transitions
(`regression_proven/already_green/still_red/regressed/new_pass`) with
`verified`. Both share one outcome-transition core and one test-name matcher
(`match_mode=exact|normalized`); a flipping test is never reported as a fix
verification and a `fail→pass` with no `still_red` is never reported as
flaky.

### 2.3 Author / select / measure loop

`scaffold` turns a symbol/signature into inert pytest/unittest skeletons with
a `write_params` hint; `select` maps changed paths to the minimal candidate
test list with a ready pytest `command_hint`; `coverage` measures
symbol→test references and emits `coverage_pct` + `untested`. All three read
their inputs from one shared code/path/test shape (`paths_json`, `tests_json`,
`code_json`), so a scaffolded test is immediately selectable and measurable
without re-pasting.

### 2.4 Per-mode user-visible capability (why not just a handoff sketch)

| Mode (folds) | Thing the agent could NOT do before |
|---|---|
| `select` (test_selector) | Turn changed paths into the minimal candidate test list with a ready pytest command — the agent runs affected tests, not the whole suite or a guessed file |
| `flaky` (flaky_detector) | Tell a flipping test from a real regression across runs with a re-run hint — lucky greens stop getting committed |
| `proof` (regression_proof) | Get a fail→pass verification with a regressions check before committing — the fix is proven, not assumed |
| `coverage` (test_coverage_map) | Get the untested-symbol list with coverage_pct — the agent sees exactly which symbols lack any test reference |
| `scaffold` (test_scaffold) | Turn a symbol/signature into inert pytest/unittest skeletons with a write hint — new tests start from structure, not a blank file |

## 3. Deletion list

Delete these 5 app dirs on implementation (handler + manifest each):
`apps/test_selector/`, `apps/flaky_detector/`, `apps/regression_proof/`,
`apps/test_coverage_map/`, `apps/test_scaffold/`.
Single survivor: `apps/test_flow/` (`manifest.py` + `handler.py` per §2).

## 4. Migration notes

- SPLIT of the superseded 11-mode `proposals/merge/diagnose.md` (original
  sketch exceeded bloat budgets). The failure-diagnosis half folds under
  SPLIT A `proposals/merge/diagnose.md` — `report/explain/repro/cluster/
  causes/blame`; do not re-add those as modes here.
- No queued proposals belong to this split (both `hypothesis_ranker` and
  `bisect_hint` fold into SPLIT A `causes`/`blame` modes); section 4 records
  no supersessions here.
- Cross-survivor handoffs (re-point at implementation time): `flaky`/`proof`
  `next_action` → `diagnose` `causes`/`blame` params; `failure_cluster`
  `selector_hint` (SPLIT A) → `select` mode; `bug_repro` scaffold hint
  (SPLIT A) → `scaffold` mode. No classifier is duplicated across survivors.
- Existing handoffs that name deleted app_ids (`test_coverage_map` /
  `assertion_audit` scaffold params, `flaky_detector` select/diagnose params,
  `regression_proof` next_action) must be re-pointed at `test_flow` mode
  params at implementation time.
- No `_lib` changes in this SPEC; if the implementer finds a shared
  outcome-transition classifier or token matcher across modes, file
  `proposals/_lib-requests.md` (gate owns `_lib`).

## 5. Simulator checks (run at implementation time, agent.md binding)

Observe, don't assert — one smoke per bullet via `tests/sim_observe.py`
semantics (open → execute → READ full context):
1. Manifest parses (`check_manifest` clean); interface renders ≤50 lines.
2. One smoke per mode (5): `select` on a changed path (candidate tests +
   command); `flaky` on pass/fail/pass runs (flaky verdict,
   `trustworthy_run=false`); `proof` on a fail→pass pair (`verified=true`);
   `coverage` on a source+test pair (pct + untested list); `scaffold` on one
   signature (inert code + `write_params`).
3. Chain proof: `scaffold` → `select` → `coverage` pastes must all
   `success=True` using only the previous mode's outputs (no hand-written
   JSON).
4. Flaky/proof separation proof: pass/fail/pass history reports `flaky`,
   never `verified`; fail→pass with no still-red reports `verified=true`,
   never `flaky`.
5. Caps proof: oversized input sets `truncated=true`; path-guard denial
   (`/etc/passwd`) returns a clean `success=False` error; empty input is a
   clean error, never an empty pass.
6. Drift proof: simulator `_dispatch` accepts exactly what production
   `AgentRunner` accepts for the enriched manifest (agent.md §3 binding).
