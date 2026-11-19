# MERGE SPEC — `diagnose` cluster, SPLIT A (`diagnose` survivor)

Status: IMPLEMENTED — survivor `apps/diagnose/` built (6 modes
report/explain/repro/cluster/causes/blame over one test-log decoder, one
traceback decoder and one token/score ranker core); folded `test_report` /
`traceback_explain` / `bug_repro` / `failure_cluster` deleted and the
`hypothesis_ranker` / `bisect_hint` SPEC sketches folded as `causes`/`blame`.
Bloat gate PASS (modes 6<=8, params 14<=14, handler 899<=900 LOC, stdlib-only,
deleted 4>=2, net -4+1=-3>=1 decrease); simulator smoke per mode observed in
`tests/sim_observe.py`.
SPLIT A of the original 11-mode `diagnose` cluster SPEC (split 2026-11-19:
the original sketch exceeded bloat budgets — 11 modes > 8, 36 params > 14,
handler > 900 LOC estimated). The test-workflow half of the original cluster
is SPLIT B: `proposals/merge/test_flow.md` (survivor `apps/test_flow/`, modes
`select|flaky|proof|coverage|scaffold`). Do NOT implement this file together
with SPLIT B — each split is an independent SPEC with its own survivor,
deletion list and commit.
Scope: 4 live apps + 2 queued proposals folded as modes of ONE survivor
`apps/diagnose/`.

## 1. Overlap table

All refs are `apps/<id>/manifest.py` + `apps/<id>/handler.py` (header
docstrings confirm the behavior; original overlap rows from the superseded
11-mode SPEC, rows 1/2/3/5/6 + the two queued proposals).

| Apps (overlap group) | Duplicated behavior | File refs |
|---|---|---|
| test_report, failure_cluster | Both consume the SAME shape: `test_report`-shaped rows `{name, status, reason?, snippet?}`. `test_report` turns the raw log into counts + named failures; `failure_cluster` groups those failures into distinct-cause clusters. Two decoders/normalizers for one input shape | `apps/test_report/manifest.py`, `apps/failure_cluster/manifest.py` |
| traceback_explain, bug_repro | Producer→consumer pair locked together: `traceback_explain` emits `{exception_type, message, frames}` + focus; `bug_repro` consumes exactly that shape (`traceback_json`) to build the repro sketch. Two tabs for one diagnosis→repro step | `apps/traceback_explain/manifest.py`, `apps/bug_repro/manifest.py` |
| failure_cluster, hypothesis_ranker (queued) | Both map failure evidence to cause categories: `failure_cluster` assigns a root-cause *category* per cluster; `hypothesis_ranker` scores a fixed cause-category table with matched signals. Grouping without ranking meets ranking without grouping — one cause-rank step | `apps/failure_cluster/manifest.py`, `proposals/hypothesis_ranker/SPEC.md` |
| bisect_hint (queued) | Ranks git-log-shaped commits against a failure signature — the only "which commit broke it" lens. Has no live-app overlap (that IS the gap: agents blame the newest commit by default). Folded as a mode, not a 5th app | `proposals/bisect_hint/SPEC.md` |
| all 6 modes | Every app emits its own verdict under a different name (`ok`, `ready`, `trustworthy`, `top_cause`, `top_commit`) on incomparable scales. No single "what broke it / what do I do next" answer exists, so the agent re-combines verdicts by eye each turn | all 4 `apps/<id>/manifest.py` outputs + both queued SPECs |

## 2. Survivor design — one app: `diagnose` (SPLIT A)

One tab-state, offline, read-only app (never executes tests or code).
The `mode` param selects the step; every mode keeps its current
input/output contract (params/outputs below are the union of the existing
manifests, namespaced per mode where they clash, consolidated to ≤14 params).
Extension-only: imports `core.app.app_manager.AppHandler` + `apps/_lib.*`
only; stdlib `json/re/collections/ast`; no file/shell/network I/O beyond
guarded reads; paths are data or path-guarded reads only.
Cause-rank and commit-blame sessions persist in this app's own tab
(`op=list|clear`); the other modes stay stateless like today.

### 2.1 Enriched manifest sketch

```python
MANIFEST = {
    "app_id": "diagnose",
    "name": "Diagnose",
    "description": (
        "Read-only unified failure-diagnosis loop for the coding loop: one "
        "mode param selects report/explain/repro/cluster/causes/blame steps "
        "over supplied test results, tracebacks, sources or commit lists; "
        "cause-rank mode scores competing hypotheses with a discriminating "
        "test, commit-blame mode ranks suspect commits. Stdlib, tab-state, "
        "no execution."
    ),
    "parameters": [
        {"name": "mode", "type": "string", "required": True, "enum": [
            "report", "explain", "repro", "cluster", "causes", "blame"]},
        # shared transport
        {"name": "op", "type": "string", "default": "run",
         "enum": ["run", "list", "clear"]},
        {"name": "state_json", "type": "string", "default": ""},
        {"name": "max_rows", "type": "integer", "default": 30},
        {"name": "max_chars", "type": "integer", "default": 240},
        {"name": "top_k", "type": "integer", "default": 5},
        # report/cluster (one test-result shape)
        {"name": "failures_json", "type": "string", "default": "[]"},
        # explain/repro/causes (producer->consumer traceback shape)
        {"name": "traceback_json", "type": "string", "default": ""},
        {"name": "source", "type": "string", "default": ""},
        # causes (folded hypothesis_ranker evidence)
        {"name": "evidence_json", "type": "string", "default": "{}"},
        # blame (folded bisect_hint commit log + failure signature)
        {"name": "commits_json", "type": "string", "default": "[]"},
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
        {"name": "failures", "type": "list"},
        {"name": "frames", "type": "list"},
        {"name": "focus", "type": "string"},
        {"name": "code", "type": "string"},
        {"name": "ready", "type": "boolean"},
        {"name": "clusters", "type": "list"},
        {"name": "distinct_causes", "type": "integer"},
        {"name": "hypotheses", "type": "list"},
        {"name": "top_cause", "type": "string"},
        {"name": "discriminating_test", "type": "string"},
        {"name": "candidates", "type": "list"},
        {"name": "top_commit", "type": "string"},
        {"name": "tie", "type": "boolean"},
        {"name": "truncated", "type": "boolean"},
        {"name": "error", "type": "string"},
    ],
}
```

Budget accounting (binding, mirrors `scripts/bloat_check.py`):
modes = `len(mode.enum)` = **6 ≤ 8**; params = **14 ≤ 14** (12 sketch params
+ `text`/`path` transport for report/explain); handler target
**899 ≤ 900 LOC** (one test-result decoder + one transition/cause-ranker core, no
per-mode re-implemented walkers); interface ≤ **50 lines per mode** via
`apps/_lib/interface` (`_INTERFACE_MAX_LINES=50`, one compact line per output);
no third-party imports (stdlib + `requirements.txt` only); deletions
**4 ≥ 2**, catalog net **4 deleted − 1 created = 3 ≥ 1**.

`opts_json` consolidates the original per-mode knobs unchanged: `threshold`,
`match_mode` (`exact|normalized`), `style` (`pytest|unittest|bare`),
`focus_index`, `line`, `recency_weight`, `suspect_file`, `suspect_symbol`.
`evidence_json` consolidates `changes_json`/`errorpaths_json`/`callsites_json`/
`symptoms`; `commits_json` carries `{hash, date?, message, files?, author?}`
rows plus the failure signature — all data only, never runs git.

### 2.2 Cause-rank mode (folds `hypothesis_ranker`)

`causes` scores the fixed cause-category table
(import, attribute/None, type, assertion/logic, timeout/performance,
io/path/permission, dependency/version, syntax, data/schema, concurrency)
against `failures_json` + `traceback_json` + `evidence_json`, weighted by the
fixed source-reliability order (error-name/traceback > changed symbol >
call-site finding > free text). Emits capped ranked `hypotheses` with
`score`, `confidence`, matched `signals`, `reason`, `tie` flag, `top_cause`,
a `discriminating_test` per top hypothesis (the concrete check that would
tell the top two apart), and paste-ready `repro` / `select` params.
Named ranking sessions persist in this app's own tab (`op=list|clear`).

### 2.3 Commit-blame mode (folds `bisect_hint`)

`blame` scores a capped git-log-shaped commit list against the failure
signature (tokens + `suspect_file`/`suspect_symbol`) by token overlap +
path/symbol match + configurable `recency_weight`. Emits capped ranked
`candidates` with matched signals, `tie` flag, `top_commit`, and paste-ready
`git.diff` / `repro` / `select` params. Commit hashes, files and messages are
data only — never runs git.

### 2.4 Per-mode user-visible capability (why not just a handoff sketch)

| Mode (folds) | Thing the agent could NOT do before |
|---|---|
| `report` (test_report) | Turn a raw pytest/unittest log into counts + named failing rows with an ok flag — the red log becomes a citable result instead of scrollback re-read every turn |
| `explain` (traceback_explain) | Turn a traceback into ordered frames with the focused file:line and its source line — the agent opens the exact line instead of eyeballing the stack |
| `repro` (bug_repro) | Turn a traceback + source into an inert runnable snippet with inferred stubs and a needs list — the failure becomes re-runnable in `python_sandbox` instead of re-derived setup each turn |
| `cluster` (failure_cluster) | Turn N failures into K distinct-cause groups with a representative each — 20 red tests become e.g. 3 causes, so the agent fixes causes not symptoms |
| `causes` (hypothesis_ranker) | Get RANKED competing root-cause hypotheses with matched evidence and a discriminating next test — the agent stops fixing the first plausible cause and runs the check that tells two causes apart |
| `blame` (bisect_hint) | Get a ranked shortlist of suspect commits with matched signals and exact `git diff` params — the agent inspects the 3–5 likely culprits instead of blaming the newest commit |

## 3. Deletion list

Delete these 4 app dirs on implementation (handler + manifest each):
`apps/test_report/`, `apps/traceback_explain/`, `apps/bug_repro/`,
`apps/failure_cluster/`.
Single survivor: `apps/diagnose/` (`manifest.py` + `handler.py` per §2).

## 4. Migration notes

- SPLIT of the superseded 11-mode `proposals/merge/diagnose.md` (original
  sketch exceeded bloat budgets). The test-workflow half folds under SPLIT B
  `proposals/merge/test_flow.md` — `select/flaky/proof/coverage/scaffold`;
  do not re-add those as modes here.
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
- Cross-survivor handoffs (re-point at implementation time): `failure_cluster`
  `selector_hint` → `test_flow` `select` mode; `bug_repro` scaffold hint →
  `test_flow` `scaffold` mode; `test_flow` `flaky`/`proof` `next_action` →
  `diagnose` `causes`/`blame` params. No classifier is duplicated across
  survivors.
- No `_lib` changes in this SPEC; if the implementer finds a shared
  test-result decoder or transition classifier across modes, file
  `proposals/_lib-requests.md` (gate owns `_lib`).

## 5. Simulator checks (run at implementation time, agent.md binding)

Observe, don't assert — one smoke per bullet via `tests/sim_observe.py`
semantics (open → execute → READ full context):
1. Manifest parses (`check_manifest` clean); interface renders ≤50 lines.
2. One smoke per mode (6): `report` on a failing pytest log; `explain` on a
   2-frame traceback; `repro` on that traceback + inline source (paste the
   snippet into `python_sandbox` — must reproduce the error, hand-off proof);
   `cluster` on 3 near-duplicate failures (1 cluster); `causes` on
   failure+traceback+symptoms (ranked hypotheses + `top_cause`); `blame` on a
   3-commit log + suspect file (ranked `candidates`).
3. Chain proof: `report` → `cluster` → `causes` → `repro` pastes must all
   `success=True` using only the previous mode's outputs (no hand-written
   JSON).
4. Caps proof: oversized input sets `truncated=true`; path-guard denial
   (`/etc/passwd`) returns a clean `success=False` error; empty input is a
   clean error, never an empty pass.
5. Drift proof: simulator `_dispatch` accepts exactly what production
   `AgentRunner` accepts for the enriched manifest (agent.md §3 binding).
