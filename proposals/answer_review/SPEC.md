# Proposal: `answer_review` (net)

Status: accepted by gate (2026-11-17) — built by dept/net and merged to main by gate (2026-11-17); live in `apps/answer_review/`. See `proposals/README.md`.

## Purpose (the weakness)
The research loop now has an app for every *step* and a composer for the
deliverable: `query_planner` → `web_search` → `fetch_url` → `html_to_text` →
`claim_extract` → `source_notebook` → `evidence_matrix` → `claim_verdict` →
`answer_draft`. What it still lacks is the **delivery gate** — the equivalent of
`test_report`/`secret_scan` in the coding loop or `plan_validate` in the compose
loop. Concretely, agents:

1. **Ship contested claims as fact.** `claim_verdict` can say a claim is
   `refuted` or `uncertain`, and `evidence_matrix` can still show gaps, but once
   `answer_draft` renders the prose nothing re-checks the finished draft against
   those verdicts — a refuted claim reads identically to a supported one.
2. **Leave dangling or noisy citations.** `answer_draft` emits inline `[n]`
   markers and a numbered source list, but no pass verifies that every `[n]`
   resolves to a registered source, that every claim is cited, or that a
   registered source is actually used.
3. **Drop goals silently.** `query_planner` sub-questions can disappear from the
   final text with no signal that coverage was lost between planning and draft.

`answer_review` is a read-only, deterministic **answer-integrity gate**: given a
draft (claims + citations), optional claim verdicts, optional registered sources
and optional planning goals, it emits a `ready` flag, capped issue rows, coverage
counts and a ready-to-paste `answer_draft` fix sketch. It does **not** run tools,
fetch, or rewrite the answer — it inspects it, exactly as `test_report` inspects
a log. Tab-state only, stdlib, no I/O, fully human-observable in the simulator.
Distinct from `answer_draft` (composes the answer) and `claim_verdict`
(per-claim computation).

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "answer_review",
    "name": "Answer Review",
    "description": (
        "Read-only delivery gate for a cited answer draft: flag uncited/dangling "
        "citations and refuted-or-uncertain claims presented as fact, check goal "
        "coverage, and emit a ready flag, capped issues and a ready-to-paste "
        "answer_draft fix sketch. No network/filesystem I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🛡️",
    "parameters": [
        {"name": "op", "type": "string", "description": "review|set_draft|set_verdicts|set_sources|set_goals|clear (default review).", "required": False, "default": "review", "enum": ["review", "set_draft", "set_verdicts", "set_sources", "set_goals", "clear"]},
        {"name": "draft", "type": "list", "description": "Claims [{text, citations:[int]}] from answer_draft; a JSON string is also accepted.", "required": False},
        {"name": "verdicts", "type": "list", "description": "Optional [{name/text, verdict: supported|refuted|uncertain, confidence}] from claim_verdict.", "required": False},
        {"name": "sources", "type": "list", "description": "Optional numbered source list; citation ints must resolve to 1..len(sources).", "required": False},
        {"name": "goals", "type": "list", "description": "Optional sub-question strings from query_planner to check coverage against.", "required": False},
        {"name": "allow_uncertain", "type": "boolean", "description": "Treat uncertain-as-fact as a warning instead of an error (default false).", "required": False, "default": False},
        {"name": "require_citations", "type": "boolean", "description": "Every claim must carry at least one resolvable citation (default true).", "required": False, "default": True},
        {"name": "max_claims", "type": "integer", "description": "Max claims reviewed (1-50).", "required": False, "default": 20},
        {"name": "max_issues", "type": "integer", "description": "Max issue rows retained (1-50).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per text/source char cap (max 2000).", "required": False, "default": 600},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a reviewable draft was parsed and reviewed.", "required": True},
        {"name": "ready", "type": "boolean", "description": "True when no error-severity issues were found (safe to deliver).", "required": True},
        {"name": "issues", "type": "list", "description": "Capped [{claim_index, severity, code, detail}] rows.", "required": False},
        {"name": "issue_count", "type": "integer", "description": "Number of issue rows retained.", "required": False},
        {"name": "claim_count", "type": "integer", "description": "Number of claims reviewed.", "required": False},
        {"name": "cited_count", "type": "integer", "description": "Claims with at least one resolvable citation.", "required": False},
        {"name": "dangling_citations", "type": "integer", "description": "Count of [n] markers that do not resolve to a registered source.", "required": False},
        {"name": "uncovered_goals", "type": "list", "description": "Capped goal strings not present in the draft text.", "required": False},
        {"name": "summary", "type": "string", "description": "Compact tab-readable review summary (capped).", "required": False},
        {"name": "fix_params", "type": "string", "description": "Capped JSON {claims, sources} sketch with refuted/uncertain claims dropped, ready to paste into answer_draft.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when claims/issues/text were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty/malformed/non-list draft or invalid op.", "required": False},
    ],
    "config_schema": [
        {"name": "max_claims", "type": "integer", "label": "Max Claims", "description": "Maximum claims reviewed (1-50).", "required": False, "default": 20},
        {"name": "max_issues", "type": "integer", "label": "Max Issues", "description": "Maximum issue rows retained (1-50).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per text/source char cap (max 2000).", "required": False, "default": 600},
    ],
}
```

## Handler plan (`handler.py`)
- Class `AnswerReviewHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  No cross-app imports, no core edits, no I/O.
- **State:** canonical `draft` / `verdicts` / `sources` / `goals` held per
  `agent_id` (the `claim_verdict`/`evidence_matrix` module-dict pattern); an
  explicit param always wins so a human can seed/transplant state. Echo the
  current state to this app's own tab via `_update_tabs` under the same
  `_tab_label` so it survives the per-turn context rebuild. Harness keys
  (`agent_id`, `_app_config`, `_tab_label`) are trusted/injected by the runner
  (issue #107) — read caps from `ctx.get_app_config` with an in-action fallback.
- **Input:** accept `draft`/`verdicts`/`sources`/`goals` as lists or JSON
  strings; cap at `max_claims`/`max_chars`; clean `success=False` errors on
  malformed JSON, non-list input, or non-dict claim entries. `set_*` ops only
  store; `review` performs the checks.
- **Checks (in order),** each emitting a capped issue row:
  1. `uncited` — a claim has no citations (when `require_citations`);
  2. `dangling_citation` — a citation int is outside `1..len(sources)` when a
     `sources` list is present (count all, cap issue rows);
  3. `unused_source` (warning) — a registered source is never cited;
  4. `verdict_conflict` — a verdict matched to a claim by name/text
     (case-insensitive substring) is `refuted` → `error`, or `uncertain` →
     `error` unless `allow_uncertain` (then `warning`); `supported` verdicts
     add nothing;
  5. `uncovered_goal` (warning) — a goal string is not found (case-insensitive
     substring) in the concatenated draft text.
- **Result:** `ready = (no error-severity issues)`; `fix_params` = capped JSON
  `{"claims": [...supported-only...], "sources": [...]}` when verdicts were
  supplied, else empty. A pasted `answer_draft` action sketch is shown in the
  interface. Cap all outputs; echo result into self-tab.
- **generate_interface:** `interface.build_interface` — header
  `[answer_review] (label)`, `Ready: <bool>  Claims: N  Cited: M  Issues: K`,
  capped `claim[k] <severity> <code>: <detail>` rows, capped
  `Uncovered goals:` and `Fix:` lines via `output.truncate_lines` (~50 lines).
  Empty hint: `execute with {"op": "review", "draft": [...]}`.
- **get_action_summary:** `answer_review: ready=<bool> claims=N issues=K`.
- **Safety:** read-only, deterministic, stdlib only; no file/shell/network I/O,
  no writes, no execution, no secrets; bounded claims/issues/chars. No new
  shared helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `answer_review`.
2. `{"open_app": "answer_review", "params": {"title": "QA"}}` → READ header +
   "Not executed yet" hint.
3. `set_sources` with 2 sources; `set_draft` with 2 claims citing `[1]`/`[2]`;
   `set_verdicts` with both `supported`; `{"op": "review"}` → READ
   `ready=True`, `Claims: 2`, `Cited: 2`, `Issues: 0`.
4. Change verdict of claim 1 to `refuted`, `review` → READ a
   `refuted` → `error` issue on claim 1 and `ready=False`, plus a `fix_params`
   sketch that drops claim 1.
5. Set a claim with no citations → READ an `uncited` issue; set a citation
   `[9]` → READ `dangling_citations` grouped issue; leave source 2 uncited →
   READ an `unused_source` warning.
6. `set_goals` with a term absent from the draft → READ an `uncovered_goal`
   warning; set a verdict `uncertain`, `review` → error; repeat with
   `allow_uncertain=true` → READ it downgraded to warning.
7. `{"draft": 5}` and malformed JSON → READ clean `success=False` errors;
   `max_issues=1` on a multi-issue review → READ `truncated=True` and one row.
8. `{"list_tabs": true}` → confirm `_update_tabs` kept a single review tab;
   `{"close_tab": "<id>"}` → close loop.

## Owning dept: **net**
Rationale: it is the delivery gate of the research loop, beside `claim_verdict`
(per-claim) and `answer_draft` (composition) — stdlib-only, tab-state, no new
shared helper. Queue rank: **first in the net queue** — net is fully built/idle
and this closes the last gap in research: agents currently ship answers with
contested, uncited, or coverage-incomplete claims because nothing checks the
finished draft before it reaches the user.
