# Proposal: `evidence_sufficiency` (net)

Status: accepted by gate (2026-11-18) — built by dept/net (commit 43e852f) and merged to main by gate (2026-11-18, merge 7e8fd02, net-check #6906 PASS); live in `apps/evidence_sufficiency/`, checked off in `BATCH-QUEUE.md` and listed in README (104 apps). Gate's post-merge `tests/sim_observe.py` (exit 0, all 44 manifests OK, 104-app catalog incl. evidence_sufficiency; session start, open/execute/close, write->read roundtrip, terminal and garbage feedback all observed) is the final proof. See `proposals/README.md`.

## Purpose (the weakness)

The research loop can intake a question, plan and reformulate queries, search,
pool results, rank sources, extract passages, cluster and weigh claims, audit
time/scope/bias, and draft + review an answer. What it **cannot do is decide
whether it has researched enough**. Concretely:

1. **No stop/go gate.** `query_planner` tracks queries and `evidence_matrix`
   shows claim×source coverage, but neither says "the evidence base now answers
   the question" or "sub-question Q2 is still unsupported". An agent either
   stops on a single source and writes with false confidence, or keeps searching
   past the point of diminishing returns — the stop decision is improvised each
   turn (VISION.md lens #3).
2. **No weakest-link diagnosis.** `claim_verdict` scores a claim, `source_rank`
   scores a source, `relevance_score` scores a snippet — all local maxima. When
   the answer is weak, nothing names *which sub-question* is the reason, so the
   next query is guessed rather than aimed.
3. **No human-inspectable coverage view.** A person stepping into the simulator
   sees a dozen green verification tabs and a question spec, but no single line
   saying "3 sub-questions, 1 covered, weakest = Q2, 1 source" — the
   human-drivability rule fails exactly where the agent decides to stop.

`evidence_sufficiency` is a per-agent, tab-state **research stop/go gate**: `set`
a question spec ({text, subquestions:[{id,text,weight?}]} — the `question_intake`
shape), `assess` a capped claim/evidence set (the `claim_verdict` /
`claim_cluster` / `evidence_matrix` shape), compute per-sub-question coverage +
an overall weighted score, and emit `sufficient`, a `weakest` sub-question,
capped `gaps` with reasons, and a ready-to-paste next action — a
`query_planner.add` / `web_search` hint when insufficient, an `answer_seed.init`
hint when sufficient. `list`/`clear` manage state. Stdlib `json`/`re`, tab-state,
no I/O, no new shared helper. Distinct from `question_intake` (defines the
question, no evidence scoring), `query_planner` (query ledger/`next`),
`evidence_matrix` (claim×source conflict/coverage view, no stop decision),
`claim_verdict` (weighs one claim), `answer_review` (checks a finished draft) and
`goal_gate` (scores a composed run, not an evidence base).

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "evidence_sufficiency",
    "name": "Evidence Sufficiency",
    "description": (
        "Research-loop stop/go gate: set a question sub-question spec and assess "
        "a capped claim/evidence set into per-sub-question coverage, a weighted "
        "score, a sufficient flag, the weakest sub-question and gaps, plus a "
        "ready-to-paste query_planner.add / web_search hint when more research "
        "is needed or an answer_seed.init hint when it is not. Stdlib, "
        "tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "⚖️",
    "parameters": [
        {"name": "op", "type": "string", "description": "set|assess|list|clear (default assess). set stores the question spec; assess scores claims against it.", "required": False, "default": "assess", "enum": ["set", "assess", "list", "clear"]},
        {"name": "name", "type": "string", "description": "Question spec name for set/list; default 'default'.", "required": False, "default": "default"},
        {"name": "question", "type": "string", "description": "Question text for op=set (question_intake shape or free text).", "required": False},
        {"name": "subquestions_json", "type": "string", "description": "JSON list of {id,text,weight?} sub-questions for op=set (question_intake shape).", "required": False, "default": "[]"},
        {"name": "claims_json", "type": "string", "description": "JSON list of {id,text,subquestion?,verdict?,confidence?,evidence:[{source,stance?}]} (claim_verdict/claim_cluster/evidence_matrix shape) for op=assess.", "required": False, "default": "[]"},
        {"name": "threshold", "type": "string", "description": "Overall score needed for sufficient (0-1, default 0.7). String: validated in handler.", "required": False, "default": "0.7"},
        {"name": "min_sources", "type": "integer", "description": "Distinct sources a sub-question needs to count as covered (1-10, default 2).", "required": False, "default": 2},
        {"name": "require_supported", "type": "boolean", "description": "When true, a claim only contributes coverage if verdict is supported/supported_with_caveats (default true).", "required": False, "default": True},
        {"name": "max_subquestions", "type": "integer", "description": "Max sub-questions stored/assessed (1-20, default 8).", "required": False, "default": 8},
        {"name": "max_claims", "type": "integer", "description": "Max claims assessed (1-200, default 80).", "required": False, "default": 80},
        {"name": "max_gaps", "type": "integer", "description": "Max gap rows emitted (1-30, default 12).", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "description": "Per text/reason/hint char cap (1-500, default 240).", "required": False, "default": 240},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op completed (insufficient is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "name", "type": "string", "description": "Question spec used/affected.", "required": False},
        {"name": "coverage", "type": "list", "description": "Capped [{id,text,claims,sources,supported,verdicts,covered,score,reason}] rows in sub-question order.", "required": False},
        {"name": "score", "type": "float", "description": "Weighted mean coverage score (0-1).", "required": False},
        {"name": "sufficient", "type": "boolean", "description": "True when score >= threshold and no sub-question is uncovered.", "required": True},
        {"name": "weakest", "type": "object", "description": "Lowest-scoring {id,text,score,reason} sub-question, or null when all covered.", "required": False},
        {"name": "gaps", "type": "list", "description": "Capped [{subquestion,reason,hint}] rows for uncovered/weak sub-questions.", "required": False},
        {"name": "counts", "type": "object", "description": "{subquestions,covered,weak,uncovered,claims,sources} counts.", "required": False},
        {"name": "next_action", "type": "string", "description": "Ready-to-paste query_planner.add / web_search params when insufficient, answer_seed.init params when sufficient.", "required": False},
        {"name": "draft_hint", "type": "string", "description": "Ready-to-paste answer_seed.add_claim params for the best-supported claim (empty when insufficient).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when sub-questions/claims/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, empty question/subquestions, bad op/threshold/caps.", "required": False},
    ],
    "config_schema": [
        {"name": "threshold", "type": "string", "label": "Sufficiency Threshold", "description": "Score needed for sufficient (0-1, default 0.7).", "required": False, "default": "0.7"},
        {"name": "min_sources", "type": "integer", "label": "Min Sources", "description": "Distinct sources per sub-question to count as covered (1-10).", "required": False, "default": 2},
        {"name": "max_gaps", "type": "integer", "label": "Max Gaps", "description": "Max gap rows emitted (1-30).", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per reason/hint char cap (1-500).", "required": False, "default": 240},
    ],
}
```

## Handler plan (`handler.py`)

- Class `EvidenceSufficiencyHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`. No cross-app imports, no core edits, no file/shell/network
  I/O, no execution — it only *scores supplied data* and *emits params*.
- **State:** named question specs + last report live in this app's own tab via
  `_update_tabs` (tab-authoritative — no new module global, no #115 instance);
  `op=clear` resets. A `state_json` seed/transplant param may be added at build
  time for self-tab read-back (claim_cluster pattern). Harness keys trusted;
  caps via `ctx.get_app_config` (`_app_config_from`) with in-action fallback.
- **Scoring (deterministic):** normalize each claim's `subquestion` id; collect
  per sub-question the claim count, distinct `evidence[].source` count, and
  supported count (a claim counts when `verdict` is `supported` /
  `supported_with_caveats` and `require_supported` is true; absent verdict counts
  as neutral but still contributes a source, never a fabricated support).
  `covered = sources >= min_sources and supported >= 1`; `score =
  min(1, sources/min_sources) * (0.5 + 0.5 * supported/max(1,claims))`, clamped.
  Overall `score` = weighted mean over sub-questions (missing weight = 1).
  `sufficient = score >= threshold and counts.uncovered == 0`. `weakest` = the
  lowest score, tie-broken by sub-question order. Empty claims → all uncovered,
  `sufficient=false` (never fabricate coverage).
- **Gaps + next action:** each uncovered/weak sub-question yields a capped row
  with a fixed reason ("only 1 of 2 required sources", "no supported claims",
  "no claims") and a `query_planner.add` / `web_search` hint naming the
  sub-question text + weight. When sufficient, `next_action` is an
  `answer_seed.init` sketch built from the question text and the top claims;
  `draft_hint` carries `answer_seed.add_claim` params for the best-supported
  claim. A denied step is never implied — observe, don't assert.
- **generate_interface:** `interface.build_interface` — header
  `[evidence_sufficiency] (label)`, line `Question: <text>` (capped), line
  `Score: <0-1>  Sufficient: <bool>  Covered: <c>/<n>  Weakest: <id>`,
  capped `<covered|weak|uncovered> <id> <text> — <reason>` rows, capped `Next:`
  line via `output.truncate_lines` (~50 lines). Empty hint:
  `execute with {"op":"set","question":"...","subquestions_json":[...]} then {"claims_json":[...]}`.
- **get_action_summary:** `evidence_sufficiency: <op> -> score=<0-1> sufficient=<bool> weakest=<id>`.
- **Safety:** deterministic, tab-state only, read-only on other tabs, no
  network/file/shell I/O, no execution, no secrets; bounded
  sub-questions/claims/rows/chars; never mutates or runs another app. No new
  shared helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)

1. `python main.py -s` → select agent → install/enable `evidence_sufficiency`,
   `query_planner`, `web_search`, `answer_seed`.
2. `{"open_app":"evidence_sufficiency","params":{}}` → READ header + "set/assess" hint.
3. `set`: `question="What is X?"`, 3 sub-questions `{q1,q2,q3}` (q2 weight 2) →
   READ the stored spec.
4. `assess` claims: q1 has 2 sources + supported verdict; q2 has 1 source; q3
   has no claims → READ `coverage` rows (`q1 covered`, `q2 weak`, `q3
   uncovered`), `score`, `sufficient=false`, `weakest=q3`, capped `gaps`,
   `counts`, and the `query_planner.add` / `web_search` `next_action`.
5. Paste `next_action` into `query_planner.add` → READ accepted query; paste a
   `web_search` hint → READ the query string.
6. Add a 2-source supported claim for q2 and q3 → `assess` again → READ
   `sufficient=true`, `weakest=null`, `answer_seed.init` `next_action` and
   `draft_hint`; paste both into `answer_seed` → READ accepted question/claim.
7. Threshold path: `threshold="1.0"` with one weak sub-question → READ
   `sufficient=false`; `require_supported=false` → READ a claim without verdict
   raising that sub-question's source coverage.
8. Edge/error: `assess` with no claims → READ all uncovered + clean
   `sufficient=false`; malformed `subquestions_json`/`claims_json`, bad `op`,
   bad `threshold`, empty question → each READ a clean `success=False`;
   `max_subquestions=2`, `max_gaps=1`, `max_chars=5` → READ `truncated=true`.
9. `{"list_tabs":true}` → confirm a single evidence-sufficiency tab;
   `{"close_tab":"<id>"}` → close it.

## Owning dept: **net**

Rationale: it is research-loop control beside `query_planner`, `evidence_matrix`,
`claim_verdict` and `answer_seed` — tab-state, stdlib, no I/O, no execution, no
new shared helper, and it emits params only. Queue rank: **first in the net
queue** — net's verification stack is now deep (`claim_cluster`, `claim_drift`,
`generality_audit`, `counterevidence_plan`, `query_reformer`) but every app
answers "is this claim/source/draft good?" and none answers "is the research
done, and what is the one gap still open?". This cheap stop/go gate is the loop
control they lack: without it the agent re-decides when to stop every turn and
aims its next query by intuition (VISION.md lens #3). It does not overlap
`question_intake` (no evidence scoring), `query_planner` (no stop verdict),
`evidence_matrix` (no sufficiency score), `claim_verdict` (one claim only),
`answer_review` (post-draft) or `goal_gate` (composed-run scoring). Proposed by
ideate 2026-11-18.
