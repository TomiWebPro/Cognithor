# Proposal: `source_compare` (net)

Status: accepted by gate (2026-11-17) — built by dept/net and merged to main by gate (2026-11-17); live in `apps/source_compare/`. See `proposals/README.md`.

## Purpose (the weakness)
The research loop can plan (`query_planner`), gather (`web_search`/`fetch_url`),
prioritize (`source_rank`), pool (`search_pool`), cache (`source_notebook`),
extract claims (`claim_extract`), map evidence (`evidence_matrix`), decide
verdicts (`claim_verdict`), draft (`answer_draft`) and verify quotes
(`grounding_check`). What it cannot do is answer **"do my sources disagree?"**
directly. Concretely, agents:

1. **Miss source-to-source contradictions.** `evidence_matrix` flags conflicts
   only *within one question's* evidence list and only when the agent has
   already tagged each row `supports`/`contradicts`; `claim_verdict` needs those
   stances pre-supplied; `grounding_check` checks a quote against a single
   source. Two authoritative documents that state opposite numbers or negate
   each other are never placed side by side — the contradiction is discovered
   only if the agent happens to eyeball both tabs.
2. **Hand-copy sentences every turn.** With context rebuilt each turn, the
   relevant passages are re-read and re-compared ad hoc, inconsistently
   (VISION.md lens #3 — every wasted token is paid on EVERY turn).
3. **Cannot see agreement in the simulator.** A human stepping in sees two
   source tabs but no compact agree/contradict/unique view with the paired
   snippets and the reason for each classification.

`source_compare` is an offline, deterministic **two-source comparison gate**:
cache a bounded cleaned document per `doc_id` (paste long text once — the
`grounding_check` pattern), then `compare` two cached docs (or inline
`text_a`/`text_b`) into capped aligned statement pairs classified
`agree` / `contradict` / `unique_a` / `unique_b`, with `{id, kind, a_snippet,
b_snippet, similarity, reason}` rows, counts, a `has_conflict` flag and a
ready-to-paste `evidence_matrix` / `claim_extract` hint. It is deliberately
distinct from `grounding_check` (quote → one source), `evidence_matrix`
(question → evidence stances) and `claim_verdict` (stances → verdict). Pure
stdlib (`re`/`unicodedata`), tab-state, no I/O, fully human-observable in the
simulator.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "source_compare",
    "name": "Source Compare",
    "description": (
        "Offline deterministic two-source comparison: cache bounded cleaned "
        "documents per doc_id, compare two docs (or inline texts) into capped "
        "agree/contradict/unique_a/unique_b statement pairs with similarity, "
        "reason, a has_conflict flag and a ready-to-paste evidence hint. No I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "⚖️",
    "parameters": [
        {"name": "op", "type": "string", "description": "cache|compare|list|clear (default compare).", "required": False, "default": "compare", "enum": ["cache", "compare", "list", "clear"]},
        {"name": "doc_id", "type": "string", "description": "Document id for op=cache.", "required": False},
        {"name": "text", "type": "string", "description": "Document text for op=cache (paste once).", "required": False},
        {"name": "doc_a", "type": "string", "description": "Cached doc id A for op=compare.", "required": False},
        {"name": "doc_b", "type": "string", "description": "Cached doc id B for op=compare.", "required": False},
        {"name": "text_a", "type": "string", "description": "Inline text A (offline alternative to doc_a).", "required": False},
        {"name": "text_b", "type": "string", "description": "Inline text B (offline alternative to doc_b).", "required": False},
        {"name": "max_docs", "type": "integer", "description": "Max cached docs retained (1-30).", "required": False, "default": 12},
        {"name": "max_doc_chars", "type": "integer", "description": "Max chars per cached doc (1-20000).", "required": False, "default": 6000},
        {"name": "max_sentences", "type": "integer", "description": "Max sentences compared per side (1-200).", "required": False, "default": 60},
        {"name": "max_rows", "type": "integer", "description": "Max aligned rows emitted (1-80).", "required": False, "default": 30},
        {"name": "min_overlap", "type": "number", "description": "Below this token overlap a statement is unique (0-1, default 0.30).", "required": False, "default": 0.30},
        {"name": "agree_threshold", "type": "number", "description": "At/above this overlap with no conflict signal → agree (0-1, default 0.80).", "required": False, "default": 0.80},
        {"name": "max_chars", "type": "integer", "description": "Per snippet/reason char cap (max 1000).", "required": False, "default": 300},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op completed (a contradiction found is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "agree_count", "type": "integer", "description": "Rows classified agree.", "required": False},
        {"name": "contradict_count", "type": "integer", "description": "Rows classified contradict.", "required": False},
        {"name": "unique_a_count", "type": "integer", "description": "Rows only in source A.", "required": False},
        {"name": "unique_b_count", "type": "integer", "description": "Rows only in source B.", "required": False},
        {"name": "has_conflict", "type": "boolean", "description": "True when contradict_count > 0.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{id, kind, a_snippet, b_snippet, similarity, reason}] rows.", "required": False},
        {"name": "compare_hint", "type": "string", "description": "Ready-to-paste evidence_matrix add_evidence / claim_extract params for the top contradiction.", "required": False},
        {"name": "docs", "type": "list", "description": "Capped [{doc_id, chars}] overview (list).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when docs/sentences/rows/snippets were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty input, unknown doc_id, both/no inline texts or bad thresholds.", "required": False},
    ],
    "config_schema": [
        {"name": "max_sentences", "type": "integer", "label": "Max Sentences", "description": "Max sentences compared per side (1-200).", "required": False, "default": 60},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Max aligned rows emitted (1-80).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per snippet/reason char cap (max 1000).", "required": False, "default": 300},
    ],
}
```

## Handler plan (`handler.py`)
- Class `SourceCompareHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  No cross-app imports, no core edits, no I/O.
- **State:** a `docs` dict keyed by `agent_id` then `doc_id`, each holding
  `{text, sentences, tokens}`, echoed into this app's own tab via `_update_tabs`
  under the same `_tab_label` so it survives the per-turn context rebuild (the
  `grounding_check` tab-authoritative pattern — no new #115 global). An
  explicit `docs_state` param always wins so a human can seed/transplant
  state. Harness keys trusted/injected (#107); caps via `ctx.get_app_config`
  with an in-action fallback.
- **Cache/normalize:** `cache` stores a capped, cleaned document (collapse
  whitespace, strip control chars); split into sentences on `[.!?]` followed
  by whitespace, cap `max_sentences`; for each sentence compute a token set
  (lowercase, strip punctuation, drop stopwords) and retain the original
  snippet (cap `max_chars`). `list` emits a capped doc overview; `clear`
  removes a doc (all with `doc_id=''`).
- **Compare:** resolve each side from `doc_a`/`doc_b` (cached) or `text_a`/
  `text_b` (inline); unknown id, both missing, or both supplied for one side →
  clean `success=False` error. For each sentence in A find the best token
  overlap (Jaccard) with any B sentence and vice versa; cap rows. Classify
  each best pair:
  - `agree` — overlap ≥ `agree_threshold` and no conflict signal.
  - `contradict` — overlap ≥ `min_overlap` and a conflict signal exists:
    negation-cue presence differs (`not`/`no`/`never`/`cannot`/`isn't`/`wasn't`
    …), numeric literals differ (regex-extracted numbers, compared as
    multisets), or directional cues oppose (`increase`↔`decrease`,
    `more`↔`less`, `before`↔`after`, `up`↔`down`). The `reason` names the
    exact signal so a human can audit it.
  - `unique_a` / `unique_b` — best overlap < `min_overlap`, emitted once per
    unmatched sentence.
  Counts + `has_conflict = contradict_count > 0` (a contradiction is
  `success=True`, not an error). `compare_hint` is a ready-to-paste
  `evidence_matrix.add_evidence` / `claim_extract` param sketch for the top
  contradiction, so the disagreement enters the existing pipeline without
  hand-copying.
- **generate_interface:** `interface.build_interface` — header
  `[source_compare] (label)`, `A: <id>  B: <id>  agree=N contra=N unique=A/B`,
  capped `<kind> a="<snippet>" b="<snippet>" (sim=x) — <reason>` rows and a
  `Next:` hint via `output.truncate_lines` (~50 lines). Empty hint:
  `execute with {"op": "cache", "doc_id": "nasa", "text": "..."}` twice, then
  `{"doc_a": "nasa", "doc_b": "blog"}`.
- **get_action_summary:** `source_compare: <a> vs <b> contra=<n> agree=<n>`.
- **Safety:** deterministic, tab-state only, stdlib only; no file/shell/network
  I/O, no writes, no secrets, no execution; bounded docs/sentences/rows/chars.
  No new shared helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `source_compare`.
2. `{"open_app": "source_compare", "params": {}}` → READ header + "Not
   executed yet" hint.
3. `cache` doc `nasa` ("Launch success rate rose to 98%. The payload arrived
   intact.") and doc `blog` ("Launch success rate fell to 98%. The payload
   arrived intact.") → READ both doc rows.
4. `compare {"doc_a": "nasa", "doc_b": "blog"}` → READ one `contradict` row
   (`reason` names `rise↔fall` directional conflict) and one `agree` row,
   `has_conflict=True`, a ready-to-paste `compare_hint`.
5. Flip `blog` to "Launch success rate rose to 96%." → READ a `contradict` row
   with `reason` naming the numeric mismatch (98 vs 96).
6. Cache a doc with "It was not deployed." vs "It was deployed." → READ a
   `contradict` row with a negation-cue reason.
7. Add a sentence present only in A ("Funding was approved in June.") → READ a
   `unique_a` row; symmetric `unique_b` row for a B-only sentence.
8. `{"text_a": "...", "text_b": "..."}` inline compare → READ same row shape;
   unknown `doc_id`, both/no texts, `agree_threshold=2` → READ clean
   `success=False` errors.
9. `{"op": "list"}` → READ doc overview; `{"max_rows": 1}` / `max_sentences=1`
   → READ `truncated=True`; `{"op": "clear", "doc_id": "blog"}` → list READ
   one doc.
10. `{"list_tabs": true}` → confirm `_update_tabs` kept a single compare tab;
    `{"close_tab": "<id>"}` → close loop.

## Owning dept: **net**
Rationale: it is the missing source-to-source comparison gate of the research
loop, between `source_notebook` (cache) and `evidence_matrix`/`claim_verdict`
(stance/verdict) — offline, stdlib-only, tab-state, no new shared helper.
Queue rank: **first in the net queue**. Every net-owned app dir is already
built (including `search_pool`), so this is the next unbuilt net app to consume;
surfacing source disagreements before `claim_verdict` prevents a fabricated or
contested claim from being settled as fact in `answer_draft`.
