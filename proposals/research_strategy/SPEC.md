# Proposal: `research_strategy` (net)

Status: accepted by gate (2026-11-19) — queued in `queues/net.md`; not built yet. Queue rank: fourth in the net queue (behind the pending `contradiction_map`, `source_load_map` and `comparison_matrix`). See `proposals/README.md`.

## Purpose (the weakness)

The research loop has an app for almost every step *after* the question's kind
is known — `query_planner` decomposes, `search_pool`/`source_rank` gather,
`claim_extract`/`evidence_matrix`/`claim_verdict` mine and weigh, and
`answer_seed`→`answer_outline`→`answer_draft`→`answer_review` deliver — but
**nothing classifies the question itself as a question type and picks the
research recipe that fits it**. Every question gets the same generic
"search → verify → draft" loop:

1. **Causal questions get a fact-lookup recipe.** "Why did X happen?" is
   researched as *whether* X happened: the agent collects the fact, never the
   mechanism or disconfirming causal evidence, and `answer_review` still passes
   because it checks the agent's own captured goal, not the question's kind.
2. **Normative / value questions get reported as fact.** "Should we adopt X?"
   is answered with source counts and no criteria, stakeholders or tradeoffs,
   so a preference ships with the confidence of a measurement.
3. **Procedural questions get a claim-evidence matrix.** "How do I do X?"
   needs ordered steps, prerequisites and a verification step; instead it gets
   `evidence_matrix` rows and a flat prose answer that fails at step 4.
4. **Comparative questions get a flat wall of evidence.** `evidence_matrix` is
   claim×source; `comparison_matrix` (a pending proposal) needs a hand-built
   options×dimensions grid. Nothing detects "this is a comparison" and sets
   that grid up.
5. **The decision is re-derived by eye every turn.** On every context rebuild
   the agent silently re-decides what kind of question this is, what counts as
   evidence, and which apps to run (VISION.md lens #3); small models drift —
   answering "fastest" on Monday and "cheapest" on Tuesday for the same
   question, exactly the failure `question_intake` flags for *scope* but does
   not fix for *type*.

`research_strategy` is a deterministic, offline, tab-state **question-type →
research-strategy front end**. It classifies a raw (or `question_intake`
refined) question into a fixed eight-type taxonomy with fixed cue tables and a
confidence/tie, and for the detected type emits an **evidence-shape checklist**
(what counts as an answer), a **recommended existing-app sequence**, an
**answer template**, **stop criteria**, and ready-to-paste handoffs into
`question_intake`, `query_planner`, `search_pool`, `evidence_matrix`,
`comparison_matrix`, `answer_outline`, `answer_review` and `goal_gate`.
`op=classify` classifies; `list`/`clear` manage the cached result. It never
fetches, executes or writes to another tab — it only emits params. Stdlib
`json`/`re`/`collections`, no I/O, no new shared helper.

Taxonomy (fixed): `factual_lookup`, `definition`, `comparison`, `causal`,
`temporal`, `procedural`, `normative`, `prediction`. Cue tables are documented
(word-boundary regex + weights: primary cue = 3, secondary cue = 1); the top
type wins unless the runner-up is within `tie_margin`, in which case `tie=true`
and both are returned. No cue above threshold → `unclassified` with a gap,
never a guessed type.

Distinct from `question_intake` (detects underspecification / scope / parts —
no type or strategy), `capability_match` (generic goal→app scoring — no research
taxonomy, evidence shape or stop criteria), `query_planner` (decomposes an
already-given goal), `evidence_sufficiency` (stop by sub-question coverage —
no type), `answer_outline` (structures an already-known answer), `answer_review`
(post-draft gate), `goal_decompose` (acceptance-criteria authoring) and
`comparison_matrix` (a grid that must already be set up). No new shared helper.

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "research_strategy",
    "name": "Research Strategy",
    "description": (
        "Deterministic offline question-type to research-strategy front end: "
        "classify a raw/refined question into a fixed eight-type taxonomy, then "
        "emit the evidence shape, recommended existing-app sequence, answer "
        "template, stop criteria and ready-to-paste question_intake / "
        "query_planner / evidence_matrix / answer_outline / answer_review / "
        "goal_gate handoffs that fit that type. Stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧭",
    "parameters": [
        {"name": "op", "type": "string", "description": "classify|list|clear (default classify).", "required": False, "default": "classify", "enum": ["classify", "list", "clear"]},
        {"name": "question", "type": "string", "description": "Raw research question to classify.", "required": False, "default": ""},
        {"name": "refined_goal", "type": "string", "description": "Optional question_intake.refined_goal; preferred over question when supplied.", "required": False, "default": ""},
        {"name": "assumed_scope", "type": "string", "description": "Optional comma-separated assumed_scope flags from question_intake, carried into hints.", "required": False, "default": ""},
        {"name": "tie_margin", "type": "integer", "description": "Score gap within which the runner-up is also returned (0-10, default 1).", "required": False, "default": 1},
        {"name": "max_types", "type": "integer", "description": "Max types returned, 1-3 (default 2).", "required": False, "default": 2},
        {"name": "max_apps", "type": "integer", "description": "Max apps in the recommended sequence, 1-12 (default 6).", "required": False, "default": 6},
        {"name": "max_chars", "type": "integer", "description": "Per checklist/template/hint char cap, 1-500 (default 200).", "required": False, "default": 200},
        {"name": "agent_id", "type": "string", "description": "State owner (trusted harness id injected by the runner).", "required": False, "default": ""},
        {"name": "state_json", "type": "string", "description": "Capped JSON seed/transplant of the last classification; wins over tab state when supplied.", "required": False},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op ran (an unclassified question is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "question", "type": "string", "description": "Question actually classified (capped).", "required": False},
        {"name": "types", "type": "list", "description": "Capped [{type,score,signals}] rows, highest first.", "required": False},
        {"name": "primary", "type": "string", "description": "Winning type key, or unclassified.", "required": False},
        {"name": "tie", "type": "boolean", "description": "True when the runner-up was within tie_margin.", "required": False},
        {"name": "confidence", "type": "integer", "description": "Top score (0-3+), 0 when unclassified.", "required": False},
        {"name": "evidence_shape", "type": "list", "description": "Capped fixed checklist: what counts as an answer for this type.", "required": False},
        {"name": "app_sequence", "type": "list", "description": "Capped existing app_ids recommended for this type, in order.", "required": False},
        {"name": "answer_template", "type": "string", "description": "Capped fixed answer skeleton for this type.", "required": False},
        {"name": "stop_criteria", "type": "list", "description": "Capped fixed stop conditions for this type.", "required": False},
        {"name": "gaps", "type": "list", "description": "Capped reasons the type could not be fixed (unclassified/tie).", "required": False},
        {"name": "ready", "type": "boolean", "description": "True when a primary type was fixed and hints emitted.", "required": False},
        {"name": "intake_hint", "type": "string", "description": "Ready-to-paste question_intake params for the classified question.", "required": False},
        {"name": "query_hint", "type": "string", "description": "Ready-to-paste query_planner / search_pool params shaped for the type.", "required": False},
        {"name": "matrix_hint", "type": "string", "description": "Ready-to-paste evidence_matrix or comparison_matrix grid for comparison/causal types.", "required": False},
        {"name": "outline_hint", "type": "string", "description": "Ready-to-paste answer_outline / answer_draft params using answer_template.", "required": False},
        {"name": "review_hint", "type": "string", "description": "Ready-to-paste answer_review criteria for this type.", "required": False},
        {"name": "goal_hint", "type": "string", "description": "Ready-to-paste goal_gate.set criteria for this type.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when types/apps/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty question, bad caps/tie_margin or unknown op.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that classified (runner-injected).", "required": False},
        {"name": "state_json", "type": "string", "description": "Full capped last classification; pass back via state_json for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "tie_margin", "type": "integer", "label": "Tie Margin", "description": "Score gap within which a runner-up type is also returned (0-10).", "required": False, "default": 1},
        {"name": "max_types", "type": "integer", "label": "Max Types", "description": "Maximum types returned (1-3).", "required": False, "default": 2},
        {"name": "max_apps", "type": "integer", "label": "Max Apps", "description": "Maximum recommended apps (1-12).", "required": False, "default": 6},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per checklist/template/hint char cap (1-500).", "required": False, "default": 200},
    ],
}
```

## Handler plan (`handler.py`)

- Class `ResearchStrategyHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`/`collections`. No cross-app imports, no core edits, no
  network/file/shell I/O — it only reasons over supplied question text and
  emits params.
- **State:** the last classification lives in this app's own tab via
  `_update_tabs` (tab-authoritative — no module global, no #115 instance, same
  pattern as `question_intake`/`goal_decompose`); `state_json` is an explicit
  seed/transplant for self-tab read-back. `list` re-reads via the injected
  context, `clear` resets. Harness keys trusted; caps/tie margin via
  `ctx.get_app_config` (`_app_config_from`) with in-action fallback.
- **Decode:** prefer `refined_goal` (a `question_intake` output) over `question`;
  accept a JSON string or a wrapped `question_intake` result and scrape its
  `refined_goal`/`parts`/`assumed_scope`. Control chars scrubbed, text
  char-capped; an empty question is a clean `success=False`.
- **Classification (fixed, documented, case-insensitive word-boundary cue
  tables):** `factual_lookup` (what/is/when/who/how many/value/rate),
  `definition` (define/meaning/mean/what is X/difference between),
  `comparison` (compare/versus/vs/better/best/cheaper/faster/between X and Y),
  `causal` (why/cause/led to/because/driver/impact/effect of),
  `temporal` (trend/over time/since/until/timeline/latest/recent),
  `procedural` (how to/steps/setup/install/configure/tutorial),
  `normative` (should/worth/ethical/recommend/ought/pros and cons),
  `prediction` (will/forecast/likely/predict/expect by). Each matched cue adds
  a fixed weight (primary = 3, secondary = 1) to its type; scores are capped
  and sorted by score then fixed type order for stability. `primary` = top
  type when `score >= 3` (or the single highest when all < 3); `tie=true` and
  up to `max_types` rows returned when the runner-up is within `tie_margin`.
  No cue ≥ 3 → `primary=unclassified`, `ready=false`, `gaps` names the weak
  signal. Never guesses a type from model output or timing.
- **Per-type tables (fixed, in code, never invented):** `evidence_shape`
  (e.g. causal → "mechanism evidence", "temporal ordering", "disconfirming
  case"; normative → "explicit criteria", "stakeholder impact", "tradeoff"),
  `app_sequence` (existing app_ids only, e.g. comparison → `question_intake`
  → `query_planner` → `comparison_matrix` → `claim_verdict` →
  `answer_outline` → `answer_review`), `answer_template`, `stop_criteria`.
  All capped by `max_apps`/`max_chars`.
- **Handoffs:** `intake_hint` re-runs `question_intake` on the question;
  `query_hint` shapes `query_planner`/`search_pool` queries for the type;
  `matrix_hint` sets an `evidence_matrix` or `comparison_matrix` grid;
  `outline_hint` seeds `answer_outline`/`answer_draft` with the template;
  `review_hint`/`goal_hint` give `answer_review`/`goal_gate` type-appropriate
  criteria. All are ready-to-paste params — never a fetched source, executed
  app or asserted fact.
- **generate_interface:** `interface.build_interface` — header
  `[research_strategy] (label)`, line
  `Type: <primary>  Confidence: <n>  Tie: <bool>  Ready: <bool>  Apps: <k>`,
  capped `Signals: ...`, `Evidence: ...`, `Apps: ...`, `Stop: ...` rows and a
  capped `Next:` line via `output.truncate_lines` (~50 lines). Empty hint:
  `execute with {"question":"..."}`.
- **get_action_summary:**
  `research_strategy: <op> -> type=<primary> apps=<k> ready=<bool>`.
- **Safety:** deterministic, tab-state only, read-only on other tabs, stdlib,
  no network/file/shell I/O, no execution, no secrets; bounded types/apps/rows/
  chars; never mutates or runs another app, never asserts which answer is
  correct. No new shared helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)

1. `python main.py -s` → select agent → install/enable `research_strategy`,
   `question_intake`, `query_planner`, `search_pool`, `evidence_matrix`,
   `comparison_matrix`, `answer_outline`, `answer_review`, `goal_gate`.
2. `{"open_app":"research_strategy","params":{}}` → READ header + "provide
   question" hint.
3. `classify` `{"question":"What is the current version?"}` → READ
   `primary=factual_lookup`, `confidence>=3`, `ready=true`, a non-empty
   `evidence_shape`, an `app_sequence` containing `web_search`/`claim_verdict`,
   and a non-empty `query_hint`.
4. Paste `query_hint` into `query_planner`/`search_pool`, `outline_hint` into
   `answer_outline` → READ both accepted (params in the documented shape).
5. `classify` `{"question":"Why did the service outage happen?"}` → READ
   `primary=causal` with mechanism/disconfirming items in `evidence_shape`, a
   non-empty `matrix_hint`; paste into `evidence_matrix` → READ accepted.
6. `classify` `{"question":"Should we adopt X over Y?"}` → READ
   `primary=normative` (or a tie with `comparison`), an `answer_template` with
   criteria + tradeoffs, a non-empty `goal_hint`; paste into `goal_gate.set` →
   READ accepted.
7. `classify` `{"question":"How do I install the CLI?"}` → READ
   `primary=procedural`, an `app_sequence` with `step_orderer`/`plan_validate`,
   and `stop_criteria` mentioning a verification step.
8. `classify` `{"question":"Compare A and B on speed and cost"}` → READ
   `primary=comparison`, `matrix_hint` carrying an options×dimensions grid.
9. `classify` an ambiguous question with two equally-weighted type cues → READ
   `tie=true`, two `types` rows, both named in `gaps`. A cue-free string
   ("hello there") → READ `primary=unclassified`, `ready=false`, a gap reason,
   and no fabricated app_sequence.
10. Edge/error: empty `question`, bad `tie_margin`/`max_types`/`max_apps`/
    `max_chars`, unknown op → each READ a clean `success=False`; a long
    question + `max_apps=1`/`max_types=1`/`max_chars=6` → READ
    `truncated=true`.
11. `classify` a question, `list` → READ the classification re-read from the
    tab; `{"close_all_tabs":true}` then `classify` with a `state_json` seed →
    READ the same primary type (offline parity); `clear` → READ empty;
    `{"list_tabs":true}` → confirm a single research_strategy tab;
    `{"close_tab":"<id>"}` → close it.

## Owning dept: **net**

Rationale: it is the missing *front-end strategy selector* of the research loop,
beside `question_intake` — offline, deterministic, tab-state, stdlib, no I/O,
no execution, no new shared helper, emits params only. Queue rank: **fourth in
`queues/net.md`**, behind the three already-pending net entries
`contradiction_map` (false conflict), `source_load_map` (false corroboration)
and `comparison_matrix` (false completeness): those three repair errors *inside*
a research run, whereas this fixes the choice of research recipe *before* the
run, so it does not displace them. It does not overlap `question_intake`
(ambiguity/scope, no type), `capability_match` (generic goal→apps),
`query_planner` (query decomposition), `evidence_sufficiency` (stop signal),
`answer_outline` (post-evidence structure), `answer_review` (post-draft gate),
`goal_decompose` (criteria authoring) or `comparison_matrix` (requires a
hand-built grid). Proposed by ideate 2026-11-19.
