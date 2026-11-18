# Proposal: `failure_cluster` (dev)

Status: accepted by gate (2026-11-18) — built by dept/dev (commit dc11a8a) and merged to main by gate (2026-11-18, merge 492cd58); live in `apps/failure_cluster/`, checked off in `BATCH-QUEUE.md` and listed in README (127 apps). dev-check #7175 per-app CHECK PASS (both dev apps contract-compliant, manifests parse, app_id==dir, handler contract OK, owned-paths clean; sim exit 0; scheduler verifier recorded no verifier session — mechanical false-FAIL tooling noise); gate's post-merge `python3 tests/sim_observe.py` (exit 0, all 127 manifests OK, 127-app catalog incl. failure_cluster; full session start / catalog / open→execute→close / write→read roundtrip / terminal echo / garbage feedback all observed, OBSERVE SESSION COMPLETE) is the final proof. Observed: 6 normalized failures → 3 distinct causes (import/assertion/timeout), grouped=5 singletons=1, deterministic threshold-driven grouping, ready-to-paste bug_repro/traceback_explain/test_selector handoffs, record/list/offline parity, caps + clear, single tab. See `proposals/README.md`.

## Purpose (the weakness)

The coding loop can produce and judge a lot of failures, but it cannot answer
**"how many distinct bugs are behind these failures?"**:

1. **One root cause looks like twenty.** A missing dependency can fail 12 tests
   with 12 different names and 12 different tracebacks (different files/line
   numbers). `test_report` counts them, `flaky_detector` tracks each test's
   status across runs — neither groups them by error signature, so the agent
   opens 12 `bug_repro`/`traceback_explain` tabs for one bug and burns budget
   (VISION.md lens #3 — the same interpretation is re-derived every turn).
2. **Fixing one member looks like fixing all.** After patching one of those 12
   tests, a green re-run of that test reads as "the failure is handled", while
   the other 11 still fail for the same reason. Nothing says "this cluster has
   N members; fix the cause once".
3. **Triage has no root-cause axis.** `change_impact` / `git diff` prioritize by
   *file*, `test_selector` by *test name*, `assertion_audit` by *test quality*;
   none groups by *error class* (import / attribute / timeout / IO / permission
   / dependency / syntax / data), so a systemic timeout is treated like a set
   of unrelated assertion failures.
4. **The precedent exists on the research side.** `claim_cluster` groups
   near-duplicate source-tagged claims by normalized token overlap. The coding
   loop has no equivalent for failure signatures.

`failure_cluster` is a deterministic, offline **failure-signature grouper** for
the coding loop. Given a capped `failures_json` list of `test_report`-shaped
failures (`{name, status?, reason?, message?, traceback?, path?}` — a JSON string
or a native list) or raw traceback strings, it normalizes each error signature
(strips paths, line/column numbers, hex addresses, timestamps and UUIDs),
tokenizes it, unions pairs at/above a Dice-similarity `threshold`, and emits
capped `clusters` with a representative signature, member test names, a
documented root-cause category, counts, a `distinct_causes` score and
ready-to-paste `bug_repro` / `traceback_explain` / `test_selector` /
`read_from_file` handoffs for the top cluster. `op=cluster` scores supplied data
(or a recorded run); `op=record` stores a named run's failures; `list`/`clear`
manage the registry. Stdlib `json`/`re`/`collections`, tab-state, no
network/file/shell I/O, no test execution — it only reasons over supplied
results and emits params.

Distinct from `test_report` (parses one run, no cross-failure grouping),
`flaky_detector` (per-test stability across runs, keys on test name),
`traceback_explain` (explains one traceback), `bug_repro` (sketches one repro),
`regression_proof` (before/after test classification),
`change_scorecard` (finished gate flags) and `claim_cluster` (research claims,
not errors). No new shared helper.

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "failure_cluster",
    "name": "Failure Cluster",
    "description": (
        "Deterministic offline failure-signature grouper for the coding loop: "
        "normalize test_report-shaped failures, union near-duplicate error "
        "signatures, emit capped clusters with a representative, member tests, "
        "a root-cause category and a distinct-causes count plus ready-to-paste "
        "bug_repro / traceback_explain / test_selector handoffs. Stdlib, "
        "tab-state, no I/O, no test execution."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧯",
    "parameters": [
        {"name": "op", "type": "string", "description": "cluster|record|list|clear (default cluster). cluster groups failures_json or a recorded run; record stores a named run.", "required": False, "default": "cluster", "enum": ["cluster", "record", "list", "clear"]},
        {"name": "failures_json", "type": "string", "description": "JSON list of {name,status?,reason?,message?,traceback?,path?} failures (test_report shape) or raw traceback strings; accepted as string or native list.", "required": False, "default": "[]"},
        {"name": "name", "type": "string", "description": "Named run for record/list/clear (empty = current).", "required": False, "default": ""},
        {"name": "threshold", "type": "number", "description": "Minimum shingle-Dice similarity to join two failure signatures (0-1, default 0.55).", "required": False, "default": 0.55},
        {"name": "failed_only", "type": "boolean", "description": "Ignore rows whose status is a passing status (default true).", "required": False, "default": True},
        {"name": "max_failures", "type": "integer", "description": "Max failures consumed (1-100, default 40).", "required": False, "default": 40},
        {"name": "max_clusters", "type": "integer", "description": "Max clusters emitted (1-20, default 12).", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "description": "Per signature/reason/hint char cap (1-500, default 200).", "required": False, "default": 200},
        {"name": "state_json", "type": "string", "description": "Capped JSON seed/transplant of the recorded-run registry; wins over tab state when supplied.", "required": False},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op ran (a zero-cluster/no-failure result is valid).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "run_name", "type": "string", "description": "Recorded run used (or empty for inline clustering).", "required": False},
        {"name": "failure_count", "type": "integer", "description": "Failures consumed after filtering/caps.", "required": False},
        {"name": "distinct_causes", "type": "integer", "description": "Number of clusters (estimated distinct root causes).", "required": False},
        {"name": "grouped_count", "type": "integer", "description": "Failures that joined a cluster of size >1.", "required": False},
        {"name": "singletons", "type": "integer", "description": "Clusters of size 1.", "required": False},
        {"name": "clusters", "type": "list", "description": "Capped [{representative,category,members:[names],count,reason}] rows, largest cluster first.", "required": False},
        {"name": "category_counts", "type": "object", "description": "Counts per root-cause category (import/attribute/type/assertion/timeout/io/permission/dependency/syntax/data/other).", "required": False},
        {"name": "top_cluster", "type": "string", "description": "Short label of the largest cluster (category + representative).", "required": False},
        {"name": "repro_hint", "type": "string", "description": "Ready-to-paste bug_repro params for the top cluster's representative failure.", "required": False},
        {"name": "explain_hint", "type": "string", "description": "Ready-to-paste traceback_explain params for the representative traceback.", "required": False},
        {"name": "selector_hint", "type": "string", "description": "Ready-to-paste test_selector params for the top cluster's member test names.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when failures/clusters/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed failures_json, empty input, bad cap/threshold or unknown op.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the clustering (runner-injected).", "required": False},
        {"name": "state_json", "type": "string", "description": "Full capped JSON recorded-run registry; pass back via state_json for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "threshold", "type": "number", "label": "Similarity Threshold", "description": "Shingle-Dice similarity to join failures (0-1).", "required": False, "default": 0.55},
        {"name": "max_failures", "type": "integer", "label": "Max Failures", "description": "Maximum failures consumed (1-100).", "required": False, "default": 40},
        {"name": "max_clusters", "type": "integer", "label": "Max Clusters", "description": "Maximum clusters emitted (1-20).", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per signature/reason/hint char cap (1-500).", "required": False, "default": 200},
    ],
}
```

## Handler plan (`handler.py`)

- Class `FailureClusterHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`/`collections`. No cross-app imports, no core edits, no
  file/shell/network I/O, no test execution — it only reasons over supplied
  failure results and emits params.
- **State:** named recorded runs live in this app's own tab via `_update_tabs`
  (tab-authoritative — no module global, no #115 instance); `state_json` is an
  explicit seed/transplant for self-tab read-back (the `regression_proof`
  snapshot pattern). `op=record` stores a named failure list; `cluster` uses
  inline `failures_json` when given, else the named/current recorded run;
  `list`/`clear` manage it. Harness keys trusted; caps/threshold via
  `ctx.get_app_config` (`_app_config_from`) with in-action fallback.
- **Decode & normalize (deterministic):** each row's signature is the error
  class + message (from `message` / `reason` / last traceback line), with file
  paths (`/.../*.py`, `C:\...`), `line N`/`:N:M`, `0x[0-9a-f]+`, ISO timestamps
  and UUIDs removed; lowercase, punctuation-folded, stopword-light token stream.
  Raw string rows are treated as `message`. Passing-status rows are dropped when
  `failed_only`. All loops bounded by `max_failures`/`max_clusters`.
- **Cluster:** word bigram+trigram shingle multisets, Dice similarity, union-find
  over pairs at/above `threshold` (transitive), stable representative = the
  lowest original-index signature in each cluster. Clusters sorted by size desc
  then representative; `distinct_causes = len(clusters)`.
- **Categorize (fixed, documented keyword table on the normalized signature):**
  `module not found`/`importerror`→import, `attributeerror`/`has no attribute`→
  attribute, `typeerror`→type, `assertionerror`/`expected`/`got`→assertion,
  `timeout`/`timed out`/`deadline`→timeout, `filenotfound`/`no such file`→io,
  `permission denied`/`eacces`→permission, `dependency`/`version conflict`→
  dependency, `syntaxerror`/`indentationerror`→syntax, `keyerror`/`indexerror`/
  `valueerror`→data, else `other`. First match wins; never a guessed cause when
  no signal matches.
- **Handoffs:** `repro_hint` = `bug_repro` params (name + error + path) for the
  top cluster's representative; `explain_hint` = `traceback_explain` params with
  the representative traceback; `selector_hint` = `test_selector` params for the
  member test names, so one fix is re-tested across the whole cluster.
- **generate_interface:** `interface.build_interface` — header
  `[failure_cluster] (label)`, line `Failures: <f>  Causes: <c>  Grouped: <g>  Singletons: <s>  Top: <top>`,
  capped `<count>x <category> <representative> (<member names...>)` cluster rows,
  capped `Next:` lines via `output.truncate_lines` (~50 lines). Empty hint:
  `execute with {"failures_json":[{name,message,traceback?}]}`.
- **get_action_summary:**
  `failure_cluster: <op> -> failures=<f> causes=<c> grouped=<g> top=<category>`.
- **Safety:** deterministic, tab-state only, read-only on other tabs, no
  network/file/shell I/O, no test execution, no secrets; bounded
  failures/clusters/rows/chars; never mutates or runs another app, never invents
  a category or a cause not backed by a matched signal. No new shared helper
  (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)

1. `python main.py -s` → select agent → install/enable `failure_cluster`,
   `test_report`, `bug_repro`, `traceback_explain`, `test_selector`,
   `read_from_file`.
2. `{"open_app":"failure_cluster","params":{}}` → READ header + "provide
   failures_json" hint.
3. `cluster` six failures: three with `ModuleNotFoundError: No module named
   'foo'` (different test names, paths and line numbers), two with
   `AssertionError: expected 3 got 4`, one with `TimeoutError: timed out after
   3s` → READ `failure_count=6`, `distinct_causes=3`, cluster sizes 3/2/1,
   `category_counts` import=3/assertion=2/timeout=1, `top_cluster` naming the
   import cluster and its three member test names.
4. `threshold=0.99` on the same data → READ more clusters (less grouping),
   proving grouping is threshold-driven and deterministic.
5. READ `repro_hint`; paste into `bug_repro` → READ accepted. READ
   `explain_hint`; paste into `traceback_explain` → READ accepted. READ
   `selector_hint`; paste into `test_selector` → READ accepted with the three
   member names.
6. `record` a named run with the same failures, then `cluster` with no inline
   data → READ the identical result (offline parity); `list` → READ the run.
7. Feed a passing row among failures with `failed_only=true` → READ it excluded
   and `failure_count` reduced; `failed_only=false` → READ it included.
8. Edge/error: malformed `failures_json`, empty input, bad `threshold`/
   `max_failures`/`max_clusters`/`max_chars`, unknown op → each READ a clean
   `success=False`; `max_failures=2`, `max_clusters=1`, `max_chars=6` → READ
   `truncated=true`.
9. `clear` → READ empty; `{"list_tabs":true}` → confirm a single
   failure_cluster tab; `{"close_tab":"<id>"}` → close it.

## Owning dept: **dev**

Rationale: it is the missing *root-cause grouping* step of the coding loop,
beside `test_report`, `flaky_detector`, `traceback_explain` and `bug_repro` —
offline, deterministic, tab-state, stdlib, no I/O, no execution, no new shared
helper, emits params only. Queue rank: **first in the dev queue** — a single
root cause routinely fails many tests, and today the agent diagnoses and re-audits
each failure separately every turn (VISION.md lens #3), so this cheap grouping
turns "12 red tests" into "1 bug, 12 members" for the existing diagnose/repro
stack. It does not overlap `test_report` (one run's parse), `flaky_detector`
(per-test stability), `traceback_explain`/`bug_repro` (one failure),
`regression_proof` (before/after) or `claim_cluster` (research claims).
Proposed by ideate 2026-11-18.
