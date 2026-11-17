# Proposal: `grounding_check` (net)

Status: accepted by gate (2026-11-17) — built by dept/net and merged to main by gate (2026-11-17); live in `apps/grounding_check/`. See `proposals/README.md`.

## Purpose (the weakness)
The research loop has an app for nearly every *step*: `query_planner` →
`web_search`/`fetch_url` → `html_to_text` → `claim_extract` → `source_notebook`
→ `source_rank` → `evidence_matrix` → `claim_verdict` → `answer_draft` →
`answer_review`. But **nothing verifies that a recorded quote actually came from
the source it is attributed to**. Concretely, agents:

1. **Ship misattributed / hallucinated quotes.** `claim_extract` mines candidate
   `{claim, quote}` rows and `source_notebook` stores them, but the quote is
   taken on faith. A fabricated or paraphrased-by-mistake quote flows through
   `evidence_matrix`, `claim_verdict`, `answer_draft` and even `answer_review`
   (which only checks that a `[n]` citation *resolves*, not that the quoted text
   exists in the source) and is delivered as fact.
2. **Re-paste long source text every turn.** To check grounding today an agent
   would have to re-read the whole fetched page and eyeball it — burning context
   on every turn for each quote (VISION.md auditor lens #3, waste).
3. **Cannot localize support.** There is no answer to "where in this document
   does the claim appear?", so a human stepping into the simulator cannot see
   which part of a source backs a claim.

`grounding_check` is a deterministic, offline **quote-to-source verifier** held
in tab state. It can cache a bounded, cleaned document per `doc_id` (so long text
is pasted once), then check one or many `{id, quote}` rows against that document
(or against inline `text`): it tries strict substring, then case/whitespace/
punctuation-folded substring, then a bounded best-window token-overlap match,
and emits `{id, grounded, method, similarity, position, matched_snippet, reason}`
rows with counts and an `all_grounded` flag. It is deliberately distinct from
`claim_extract` (mines candidates), `source_notebook` (stores evidence),
`claim_verdict` (weights evidence) and `answer_review` (checks citations). Pure
stdlib, offline, tab-state, fully human-observable in the simulator — a
pre-delivery grounding gate parallel to `test_report`/`secret_scan`.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "grounding_check",
    "name": "Grounding Check",
    "description": (
        "Offline quote-to-source verifier: cache a bounded cleaned document per "
        "doc_id, then check one or many {id, quote} rows against it (or inline "
        "text) with strict/folded/token-window matching -> grounded rows with "
        "method, similarity, position and matched snippet, counts and an "
        "all_grounded flag. No I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🔎",
    "parameters": [
        {"name": "op", "type": "string", "description": "check|add_doc|list_docs|clear (default check).", "required": False, "default": "check", "enum": ["check", "add_doc", "list_docs", "clear"]},
        {"name": "doc_id", "type": "string", "description": "Document id for add_doc/clear, or the source to check against.", "required": False},
        {"name": "url", "type": "string", "description": "Optional source URL label stored with the document (add_doc).", "required": False},
        {"name": "text", "type": "string", "description": "Document text for add_doc, or inline source text for check when no doc_id is given.", "required": False},
        {"name": "quotes", "type": "list", "description": "Rows {id, quote} to verify (op=check).", "required": False},
        {"name": "quote", "type": "string", "description": "Single quote string to verify (op=check convenience).", "required": False},
        {"name": "quote_id", "type": "string", "description": "Id for the single quote (default 'q1').", "required": False, "default": "q1"},
        {"name": "mode", "type": "string", "description": "strict=exact substring; loose=case/whitespace/punctuation folded; token=best-window token overlap (default loose).", "required": False, "default": "loose", "enum": ["strict", "loose", "token"]},
        {"name": "window", "type": "integer", "description": "Token window size for mode=token (10-200).", "required": False, "default": 40},
        {"name": "min_similarity", "type": "number", "description": "Similarity threshold for grounded in mode=token (0-1).", "required": False, "default": 0.6},
        {"name": "max_docs", "type": "integer", "description": "Max cached documents (1-30).", "required": False, "default": 10},
        {"name": "max_doc_chars", "type": "integer", "description": "Char cap per cached document (max 20000).", "required": False, "default": 4000},
        {"name": "max_quotes", "type": "integer", "description": "Max quotes checked per call (1-50).", "required": False, "default": 20},
        {"name": "max_quote_chars", "type": "integer", "description": "Char cap per quote (max 2000).", "required": False, "default": 400},
        {"name": "max_chars", "type": "integer", "description": "Per matched-snippet char cap (max 1000).", "required": False, "default": 200},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op completed (ungrounded quotes still success).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "doc_id", "type": "string", "description": "Document affected.", "required": False},
        {"name": "checks", "type": "list", "description": "Capped [{id, quote, grounded, method, similarity, position, matched_snippet, reason}] rows (check).", "required": False},
        {"name": "total", "type": "integer", "description": "Quotes checked.", "required": False},
        {"name": "grounded_count", "type": "integer", "description": "Quotes grounded in the source.", "required": False},
        {"name": "ungrounded_count", "type": "integer", "description": "Quotes not found in the source.", "required": False},
        {"name": "all_grounded", "type": "boolean", "description": "True when every checked quote was grounded.", "required": False},
        {"name": "lowest_similarity", "type": "number", "description": "Lowest similarity among grounded token-mode matches.", "required": False},
        {"name": "docs", "type": "list", "description": "Capped [{doc_id, url, chars}] overview (list_docs).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when docs/quotes/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on missing text/doc, invalid mode, unknown doc_id or empty quotes.", "required": False},
    ],
    "config_schema": [
        {"name": "max_docs", "type": "integer", "label": "Max Docs", "description": "Maximum cached documents (1-30).", "required": False, "default": 10},
        {"name": "max_doc_chars", "type": "integer", "label": "Max Doc Chars", "description": "Char cap per cached document (max 20000).", "required": False, "default": 4000},
        {"name": "max_quotes", "type": "integer", "label": "Max Quotes", "description": "Maximum quotes checked per call (1-50).", "required": False, "default": 20},
        {"name": "max_quote_chars", "type": "integer", "label": "Max Quote Chars", "description": "Char cap per quote (max 2000).", "required": False, "default": 400},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per matched-snippet char cap (max 1000).", "required": False, "default": 200},
    ],
}
```

## Handler plan (`handler.py`)
- Class `GroundingCheckHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  No cross-app imports, no core edits, no filesystem/network I/O.
- **State:** a `docs` dict `{doc_id: {text, url}}`, tab-authoritative via an
  explicit `docs_state` param plus `_update_tabs` echo under the same
  `_tab_label` — the pattern used by handoff_card/branch_gate/run_log (no
  module-global ledger, so no new #115 instance). An explicit `docs_state`
  always wins so a human can seed/transplant state. Harness keys are
  trusted/injected (`agent_id` preserved, `_`-prefixed keys stripped per #107);
  read caps via `ctx.get_app_config` with in-action fallback.
- **add_doc / list_docs / clear:** store the document text capped at
  `max_doc_chars` (via `output.truncate_text`), reject duplicate `doc_id`,
  cap docs at `max_docs`, store optional `url`; `list_docs` emits capped
  `{doc_id, url, chars}`; `clear` removes a doc (or all when no id).
- **check:** resolve the source text from `doc_id` (cached) or inline `text`;
  gather quote rows from `quotes` (or a single `quote`/`quote_id`), cap at
  `max_quotes`, cap each quote at `max_quote_chars`. Matching per quote:
  - `strict` → exact substring of the source;
  - `loose` → fold both (`unicodedata.normalize`, casefold, collapse
    whitespace, drop punctuation) then substring; carry char `position`;
  - `token` → tokenize into words, slide a `window`-token source window,
    score by token-set/difflib overlap, take the best, grounded when
    `similarity >= min_similarity`; carry `similarity` + `position`.
  Emit `matched_snippet` (capped at `max_chars`) around the hit. Count
  grounded/ungrounded, `all_grounded`, `lowest_similarity`. Missing source,
  unknown `doc_id`, empty quotes, invalid `mode` → clean `success=False`
  errors. Ungrounded quotes are a valid result (`success=True`), not an error.
- **generate_interface:** `interface.build_interface` — header
  `[grounding_check] (label)`, `Docs: N  Checks: grounded/total  All grounded: yes/no`,
  capped numbered `1. [ok] <id> — <method> sim=<x.xx> pos=<n> — <snippet>` rows
  and an `Ungrounded:` block via `output.truncate_lines` (~50 lines). Empty
  hint: `execute with {"op": "add_doc", "doc_id": "d1", "text": "..."}` then
  `{"quotes": [{"id": "q1", "quote": "..."}]}`.
- **get_action_summary:** `grounding_check: checks=N grounded=M all=<bool>`.
- **Safety:** deterministic, offline, stdlib only (`re`, `difflib`,
  `unicodedata`); no file/shell/network I/O, no writes, no secrets, no
  execution; bounded docs/quotes/chars. No new shared helper (reuses
  `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `grounding_check`.
2. `{"open_app": "grounding_check", "params": {}}` → READ header + "Not
   executed yet" hint.
3. `{"command": "execute", "app_id": "grounding_check", "action": {"op": "add_doc", "doc_id": "d1", "url": "https://example.com/a", "text": "The probe measured 20% faster throughput in benchmark A during 2025 trials."}}`
   → READ `Docs: 1`; `{"op": "list_docs"}` → READ `d1` with char count.
4. `{"action": {"doc_id": "d1", "quotes": [{"id": "q1", "quote": "20% faster throughput in benchmark A"}]}}`
   → READ `Checks: 1/1`, `All grounded: yes`, an `[ok]` row with `method=loose`
   and a `matched_snippet` containing the quote.
5. `{"doc_id": "d1", "mode": "token", "quote_id": "q2", "quote": "benchmark A measured faster 20% throughput"}`
   → READ a token-mode row with `sim=<x.xx>` and `All grounded: yes/no`.
6. `{"doc_id": "d1", "quote_id": "q3", "quote": "the probe was 90% cheaper"}`
   → READ `Checks: 0/2`, `All grounded: no`, an `Ungrounded:` row for `q3`;
   confirm fabrications are flagged, not accepted.
7. `{"text": "inline source text here", "quote": "source text"}`
   → READ a grounded row using inline text (no doc needed); `{"doc_id": "nope", "quote": "x"}`
   and `{"quotes": []}` → READ clean `success=False` errors.
8. Cap probes: `max_doc_chars=5` on add → READ `truncated=True`;
   `{"op": "clear", "doc_id": "d1"}` → list_docs READ empty.
9. `{"list_tabs": true}` → confirm `_update_tabs` kept a single grounding tab;
   `{"close_tab": "<id>"}` → close loop.

## Owning dept: **net**
Rationale: it is the pre-delivery grounding gate of the research loop, beside
`claim_extract` (mines quotes), `source_notebook` (stores them) and
`answer_review` (checks citations) — offline, stdlib, tab-state, no new shared
helper. Queue rank: **first in the net queue** — net is fully built/idle and
this closes the last anti-hallucination blind spot: a fabricated or misattributed
quote currently passes every downstream gate and ships as fact, so verifying
quotes against source text before `answer_draft`/`answer_review` protects the
whole research pipeline.
