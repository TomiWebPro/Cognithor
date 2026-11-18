# Proposal: `hypothesis_ranker` (dev)

Status: accepted by gate (2026-11-18) — queued in `queues/dev.md`; not built yet. Queue rank: third in `queues/dev.md` (behind the pending `failure_cluster` and `change_brief`). See `proposals/README.md`.

## Purpose (the weakness)

The coding loop can orient, reproduce, explain a traceback, group failures,
audit untested error paths, map call sites, plan a patch, test, gate and commit —
but it cannot **rank why a failure happened**. Faced with a red test the agent
fixes the first plausible cause, and when that fails it re-derives the diagnosis
from the same pile of tabs on every context rebuild (VISION.md lens #3):

1. **Failure grouping is not cause ranking.** `failure_cluster` normalizes and
   unions near-duplicate error signatures and assigns a root-cause *category*,
   but it never weighs competing causes for one bug or says which evidence
   supports each.
2. **Single-failure apps are descriptive.** `traceback_explain` renders one
   traceback, `bug_repro` reproduces one failure, `error_path_audit` lists
   untested raise/except paths, `change_impact`/`call_site_audit` show affected
   symbols and unsafe calls. Each is an isolated lens; none scores a hypothesis
   against all of them at once.
3. **There is no discriminating next step.** Nothing turns "it's probably an
   import problem or a signature mismatch" into a concrete test/query that
   would *tell the two apart*, so the agent guesses, patches, re-runs and repeats.
4. **A human in the simulator sees no ranking.** The evidence lives in a dozen
   scanner tabs and the agent re-summarizes it by eye each turn; the
   human-drivability rule fails exactly at diagnosis time.

`hypothesis_ranker` is a deterministic, offline **root-cause hypothesis
ranker**. From capped `failure_json` (`test_report`/`failure_cluster` shape),
`traceback_json` (frames with `file`/`func`/`text`), `changes_json`
(`diff_review`/`change_impact` shape), `errorpaths_json` (untested error-path
rows), `callsites_json` (`call_site_audit` findings) and free-text `symptoms`,
it applies a fixed cause-category table (import, attribute/None, type,
assertion/logic, timeout/performance, io/path/permission, dependency/version,
syntax, data/schema, concurrency) with documented signal keyword tables. For
each category it computes a deterministic score from matched signals, weighted
by a fixed source-reliability order (traceback/error-name > changed symbol >
call-site finding > free text), and emits capped ranked hypotheses — each with
`score`, `confidence`, matched `signals`, `evidence` snippets, a fixed
`reason`, a `tie` flag, a `top` category, a `discriminating_test` suggestion and
ready-to-paste `bug_repro` / `traceback_explain` / `change_impact` /
`call_site_audit` / `test_selector` / `edit_plan` handoffs. `op=rank` scores
supplied data; `list`/`clear` manage named ranking sessions in tab state. Stdlib
`json`/`re`/`collections`, offline, tab-state, no filesystem/shell/network I/O
(paths are data only, never read), no execution — it only reasons over supplied
evidence and emits params.

Distinct from `failure_cluster` (groups signatures, no ranked causes),
`traceback_explain` (one traceback), `bug_repro` (one reproduction),
`error_path_audit` (untested paths, no ranking), `change_impact` /
`call_site_audit` (one symbol's callers), `test_report` / `regression_proof`
(test evidence only), `flaky_detector` (per-test stability), `change_brief`
(review packet for a finished change) and `commit_message` (message only). No
new shared helper.

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "hypothesis_ranker",
    "name": "Hypothesis Ranker",
    "description": (
        "Deterministic offline root-cause hypothesis ranker for the coding "
        "loop: score a fixed cause-category table against a failure, traceback, "
        "diff/change impact, untested error paths, call-site findings and symptoms, "
        "emit capped ranked hypotheses with matched signals, a discriminating "
        "test and ready-to-paste bug_repro / traceback_explain / change_impact / "
        "call_site_audit / test_selector / edit_plan handoffs. Stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🔬",
    "parameters": [
        {"name": "op", "type": "string", "description": "rank|list|clear (default rank). rank scores supplied evidence.", "required": False, "default": "rank", "enum": ["rank", "list", "clear"]},
        {"name": "name", "type": "string", "description": "Named ranking session for rank/list/clear (default 'default').", "required": False, "default": "default"},
        {"name": "failure_json", "type": "string", "description": "JSON list of {name,error?,reason?,signature?,category?} (test_report/failure_cluster shape).", "required": False, "default": "[]"},
        {"name": "traceback_json", "type": "string", "description": "JSON list of {file?,func?,line?,text?} traceback frames or lines.", "required": False, "default": "[]"},
        {"name": "changes_json", "type": "string", "description": "JSON list of {path,symbol?,added?,removed?} (diff_review/change_impact shape).", "required": False, "default": "[]"},
        {"name": "errorpaths_json", "type": "string", "description": "JSON list of untested error-path rows {symbol?,path?,raise?,reason?} (error_path_audit shape).", "required": False, "default": "[]"},
        {"name": "callsites_json", "type": "string", "description": "JSON list of {func?,path?,kind?,reason?} (call_site_audit findings shape).", "required": False, "default": "[]"},
        {"name": "symptoms", "type": "string", "description": "Free-text symptom description (<=600 chars), lowest-weight signal source.", "required": False, "default": ""},
        {"name": "min_score", "type": "integer", "description": "Drop hypotheses scoring below this (0-30, default 1).", "required": False, "default": 1},
        {"name": "max_hypotheses", "type": "integer", "description": "Max ranked hypotheses (1-12, default 6).", "required": False, "default": 6},
        {"name": "max_signals", "type": "integer", "description": "Max matched signals/evidence rows per hypothesis (1-12, default 5).", "required": False, "default": 5},
        {"name": "max_chars", "type": "integer", "description": "Per evidence/reason/hint char cap (1-500, default 200).", "required": False, "default": 200},
        {"name": "state_json", "type": "string", "description": "Capped JSON seed/transplant of the ranking registry; wins over tab state when supplied.", "required": False},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op ran (a low-score ranking is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "name", "type": "string", "description": "Ranking session used/affected.", "required": False},
        {"name": "failure_count", "type": "integer", "description": "Failure rows consumed.", "required": False},
        {"name": "signal_count", "type": "integer", "description": "Total matched signals across all categories.", "required": False},
        {"name": "hypothesis_count", "type": "integer", "description": "Hypotheses emitted after min_score/caps.", "required": False},
        {"name": "top", "type": "string", "description": "Highest-scoring cause category, or '' when none scored.", "required": False},
        {"name": "tie", "type": "boolean", "description": "True when the top score is shared by >=2 categories.", "required": False},
        {"name": "hypotheses", "type": "list", "description": "Capped ranked [{category,score,confidence,signals,evidence,reason}] rows.", "required": False},
        {"name": "unresolved", "type": "list", "description": "Capped [{source,reason}] rows for evidence that matched no cause signal.", "required": False},
        {"name": "discriminating_test", "type": "string", "description": "Fixed suggested probe that would separate the top two categories.", "required": False},
        {"name": "repro_hint", "type": "string", "description": "Ready-to-paste bug_repro params for the top category.", "required": False},
        {"name": "trace_hint", "type": "string", "description": "Ready-to-paste traceback_explain params on the supplied frames.", "required": False},
        {"name": "impact_hint", "type": "string", "description": "Ready-to-paste change_impact params for the top hypothesis' symbol.", "required": False},
        {"name": "callsite_hint", "type": "string", "description": "Ready-to-paste call_site_audit params when a signature mismatch is implicated.", "required": False},
        {"name": "test_hint", "type": "string", "description": "Ready-to-paste test_selector params for the discriminating test.", "required": False},
        {"name": "plan_hint", "type": "string", "description": "Ready-to-paste edit_plan params sketch for the top hypothesis.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when rows/signals/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, all-empty evidence or bad caps/threshold/op.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that ranked the hypotheses (runner-injected).", "required": False},
        {"name": "state_json", "type": "string", "description": "Full capped ranking registry; pass back via state_json for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "min_score", "type": "integer", "label": "Min Score", "description": "Drop hypotheses below this score (0-30).", "required": False, "default": 1},
        {"name": "max_hypotheses", "type": "integer", "label": "Max Hypotheses", "description": "Maximum ranked hypotheses (1-12).", "required": False, "default": 6},
        {"name": "max_signals", "type": "integer", "label": "Max Signals", "description": "Max signals/evidence rows per hypothesis (1-12).", "required": False, "default": 5},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per evidence/reason/hint char cap (1-500).", "required": False, "default": 200},
    ],
}
```

## Handler plan (`handler.py`)

- Class `HypothesisRankerHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`/`collections`. No cross-app imports, no core edits, no
  file/shell/network I/O, no execution — `path`/`file` strings are data only
  (never resolved or read). It only reasons over supplied evidence and emits
  params.
- **State:** named ranking sessions + last result live in this app's own tab via
  `_update_tabs` (tab-authoritative — no module global, no #115 instance);
  `state_json` is an explicit seed/transplant for self-tab read-back (the
  `change_brief` / `repo_map` pattern). `list` re-reads via the injected context,
  `clear` resets. Harness keys trusted; caps/threshold via `ctx.get_app_config`
  (`_app_config_from`) with in-action fallback.
- **Decode (deterministic):** every `*_json` accepts a JSON string or an
  already-decoded list/dict. Rows are capped, text is control-char-scrubbed and
  char-capped; a failure row with no name/error text is skipped to `unresolved`.
- **Fixed signal tables (documented, case-insensitive word-boundary regex):**
  cause categories and their cues — `import` (`importerror`, `modulenotfound`,
  `no module named`, `cannot import`); `attribute_none` (`nonetype`, `has no
  attribute`, `attributeerror`, `none`); `type` (`typeerror`, `not callable`,
  `takes ... argument`, `unpack`); `assertion_logic` (`assertionerror`, `assert`,
  `expected .* got`, `off-by-one`); `timeout_performance` (`timeout`,
  `timed out`, `slow`, `deadlock`, `took .*s`); `io_permission` (`filenotfound`,
  `permissionerror`, `enoent`, `eacces`, `is a directory`, `no such file`);
  `dependency_version` (`incompatible`, `version`, `requires`, `conflicting
  dependency`, `pkg_resources`); `syntax` (`syntaxerror`, `indentationerror`,
  `unexpected token`, `invalid syntax`); `data_schema` (`keyerror`, `schema`,
  `missing field`, `invalid json`, `type mismatch`); `concurrency`
  (`race`, `flaky`, `intermittent`, `thread`, `concurrent`). Additional
  *structural* signals are computed, not grepped: a changed symbol that matches
  a traceback frame name → `changed_frame`; a `call_site_audit` finding with
  `unsafe`/`too_many_positional`/`missing_required` → `signature_mismatch`
  (feeds `type`/`attribute_none`); an `error_path_audit` untested raise matching
  the failure error text → `untested_raise`; a failure signature category from
  `failure_cluster` → weak confirming signal for that category.
- **Scoring (deterministic):** each matched signal contributes a fixed weight by
  source reliability — traceback text / error name = 3, structural
  `changed_frame`/`signature_mismatch`/`untested_raise` = 3, diff/change row = 2,
  free-text `symptoms` = 1. `score = min(30, sum(weights))`; `confidence` is a
  fixed label from score bands (`high >= 8`, `medium >= 4`, else `low`).
  Hypotheses below `min_score` are dropped; ties broken by a fixed category
  order (import, attribute_none, type, assertion_logic, timeout_performance,
  io_permission, dependency_version, syntax, data_schema, concurrency) then
  category name. `top` is the first row; `tie` = top score shared. Absence of a
  signal is never evidence *for* a category; an all-empty/unmatched input
  yields `hypothesis_count=0`, `top=''` and a clean `success=True` with an
  `unresolved` note — never a guessed cause.
- **Discriminating test:** a fixed table maps the top-two category pair to a
  concrete probe (e.g. `import` vs `dependency_version` → "print the resolved
  module path/version in the failing environment"; `attribute_none` vs `type`
  → "assert the value is not None immediately before the offending line";
  `signature_mismatch` vs `assertion_logic` → re-run `call_site_audit` on the
  changed function). Used verbatim in `discriminating_test` and `test_hint`.
- **Handoffs:** `repro_hint` (`bug_repro`), `trace_hint` (`traceback_explain`),
  `impact_hint` (`change_impact`), `callsite_hint` (`call_site_audit`),
  `test_hint` (`test_selector`) and `plan_hint` (`edit_plan`) are ready-to-paste
  param payloads derived from the top hypothesis' matched evidence — never an
  executed patch and never a claim the cause is proven.
- **generate_interface:** `interface.build_interface` — header
  `[hypothesis_ranker] (label)`, line
  `Failures: <f>  Signals: <s>  Hypotheses: <h>  Top: <top>  Tie: <bool>`,
  capped `<n>. <category> score=<s> (<conf>) — <reason>` rows, a
  `Discriminating:` line and capped `Next:` lines via `output.truncate_lines`
  (~50 lines). Empty hint: `execute with {"failure_json":[{name,error}],
  "traceback_json":[{text}]}`.
- **get_action_summary:**
  `hypothesis_ranker: <op> -> hypotheses=<h> top=<top> tie=<bool>`.
- **Safety:** deterministic, tab-state only, read-only on other tabs, no
  network/file/shell I/O, no execution, no secrets; bounded rows/signals/chars;
  never mutates or runs another app, never asserts a cause is correct. No new
  shared helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)

1. `python main.py -s` → select agent → install/enable `hypothesis_ranker`,
   `test_report`, `failure_cluster`, `traceback_explain`, `bug_repro`,
   `error_path_audit`, `change_impact`, `call_site_audit`, `test_selector`,
   `edit_plan`.
2. `{"open_app":"hypothesis_ranker","params":{}}` → READ header + "provide
   failure_json / traceback_json" hint.
3. `rank` with a `ModuleNotFoundError: No module named 'foo'` failure plus a
   traceback frame importing `foo` → READ `top=import`, a high-confidence
   hypothesis row with matched `signals` and a `reason`; READ
   `discriminating_test`, `repro_hint`, `trace_hint`.
4. READ `repro_hint`; paste into `bug_repro` → READ accepted. READ `trace_hint`;
   paste into `traceback_explain` → READ accepted (frames carried through).
5. Add `changes_json` touching a symbol named in a traceback frame and an
   `errorpaths_json` untested raise matching the error → READ those as
   `changed_frame` / `untested_raise` signals raising the score, with the matched
   evidence snippets.
6. Add a `call_site_audit` finding `kind=too_many_positional` → READ a
   `signature_mismatch` signal boosting `type`/`attribute_none`; READ
   `callsite_hint`, paste into `call_site_audit` → READ accepted params.
7. Feed two categories with equal scores → READ `tie=true`, both rows sharing
   `top` score, and a `discriminating_test` naming the probe for that pair.
   Feed a failure with no matching signal text → READ
   `hypothesis_count=0`, `top=''`, an `unresolved` note and clean `success=True`
   (never a guessed cause).
8. Edge/error: malformed `*_json`, all-empty evidence, bad `min_score`/
   `max_hypotheses`/`max_signals`/`max_chars`, unknown op → each READ a clean
   `success=False`; long inputs + `max_hypotheses=1`, `max_signals=1`,
   `max_chars=6` → READ `truncated=true`.
9. `rank` a named session, `list` → READ it re-read from the tab; `clear` → READ
   empty; `{"list_tabs":true}` → confirm a single hypothesis_ranker tab;
   `{"close_tab":"<id>"}` → close it.

## Owning dept: **dev**

Rationale: it is the missing *diagnosis* step of the coding loop, beside the
reproduce/explain/group/audit/impact/test apps dev already owns — offline,
deterministic, tab-state, stdlib, no I/O (paths are data only), no execution, no
new shared helper, emits params only. Queue rank: **third in the dev queue**,
behind the pending `failure_cluster` (groups failures into one bug) and
`change_brief` (review packet for a finished change): grouping and review bookend
diagnosis, and this is the step that turns one bug's scattered evidence into a
ranked, human-inspectable set of causes with a discriminating next test. It does
not overlap `failure_cluster` (signature grouping), `traceback_explain` /
`bug_repro` (one failure), `error_path_audit` (untested paths),
`change_impact` / `call_site_audit` (one symbol), `test_report` /
`regression_proof` (test evidence) or `change_brief` (review packet). Proposed
by ideate 2026-11-18.
