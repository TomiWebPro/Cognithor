# Proposal: `evidence_passage` (net)

Status: accepted by gate (2026-11-18) — built by dept/net (commit e5194df) and merged to main by gate (2026-11-18); live in `apps/evidence_passage/`, queued in `queues/net.md` and `BATCH-QUEUE.md`. See `proposals/README.md`.

## Purpose (the weakness)
The research loop can find sources, verify quotes and adjudicate claims, but
it cannot answer a much more basic question: **which exact passage in the
documents I already fetched actually supports (or refutes) this claim?**

1. **`grounding_check` verifies a quote you already picked.** It answers "does
   this quote exist in the cached doc?", not "where is the sentence I need?".
   An agent that has not yet found the passage must re-read the whole document
   every turn to choose a quote — and VISION.md lens #3 says every wasted token
   in `generate_interface()` is paid on EVERY turn.
2. **`claim_extract` mines, it does not target.** It ranks generic candidate
   claims from a clean text (query/keyword overlap, numbers, citation markers),
   but given a *specific* question it still hands back a flat list of candidates
   with no notion of "this sentence is the one that answers it". `field_extract`
   pulls named fields; neither returns a located, quotable passage.
3. **`relevance_score` stops at the result list.** It ranks web result
   candidates by title/snippet before fetching; once the docs are cached there
   is no passage-level equivalent, so agents pick a sentence that merely
   *mentions* the keywords rather than one that asserts the claim.
4. **No hand-off from discovery to verification.** Even when the right sentence
   is spotted, it is hand-copied into `grounding_check` (`{doc_id, quote}`) and
   into `claim_verdict` (`evidence[].text`) on every turn, with no inspectable
   record of how the passage was chosen.

`evidence_passage` is a read-only, deterministic **passage locator over cached
documents** for the research loop: `cache` stores a bounded cleaned document
per `doc_id` (the `grounding_check`/`source_compare` tab-authoritative cache
pattern); `locate` scores sentences (or fixed-size windows) of the cached docs
— or of an inline `docs_json` list — against a `claim`/question, emitting capped
ranked `{doc_id, passage, score, method, stance_hint, position}` rows, a
`top_passage`, a `found` flag and ready-to-paste `grounding_check` /
`claim_verdict` params. Stdlib only, offline (no URLs fetched, no I/O), tab-state,
fully human-observable in the simulator. Distinct from `grounding_check`
(verify a supplied quote), `claim_extract` (mine untargeted candidates),
`relevance_score` (pre-fetch result candidates) and `source_compare` (two docs
side by side). No new shared helper.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "evidence_passage",
    "name": "Evidence Passage",
    "description": (
        "Read-only passage locator for the research loop: cache bounded cleaned "
        "documents per doc_id, score their sentences/windows against a claim, "
        "emit ranked quotable passages with stance hints and ready-to-paste "
        "grounding_check/claim_verdict params. Offline, stdlib, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧷",
    "parameters": [
        {"name": "op", "type": "string", "description": "locate|cache|list_docs|clear (default locate).", "required": False, "default": "locate", "enum": ["locate", "cache", "list_docs", "clear"]},
        {"name": "claim", "type": "string", "description": "The question/claim to locate evidence for (primary locate input).", "required": False},
        {"name": "docs_json", "type": "string", "description": "JSON list of {doc_id, text?} for inline cache/locate (primary input).", "required": False},
        {"name": "doc_id", "type": "string", "description": "Restrict locate to one cached doc_id; also the id for op=clear.", "required": False, "default": ""},
        {"name": "doc_state", "type": "string", "description": "Capped JSON seed/transplant of the cached docs; wins over tab state when supplied.", "required": False},
        {"name": "mode", "type": "string", "description": "sentence=split on sentence boundaries; window=fixed-char windows (default sentence).", "required": False, "default": "sentence", "enum": ["sentence", "window"]},
        {"name": "window_chars", "type": "integer", "description": "Window size for mode=window (80-2000).", "required": False, "default": 420},
        {"name": "min_score", "type": "string", "description": "Minimum 0-1 score for a passage to count as found (default 0.15). String: validated in handler.", "required": False, "default": "0.15"},
        {"name": "max_docs", "type": "integer", "description": "Max cached documents (1-30).", "required": False, "default": 10},
        {"name": "max_doc_chars", "type": "integer", "description": "Char cap per cached document (1-20000).", "required": False, "default": 5000},
        {"name": "max_rows", "type": "integer", "description": "Max passage rows emitted (1-60).", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "description": "Per passage/sketch char cap (1-1000).", "required": False, "default": 260},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when docs were parsed and passages scored (not_found is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "docs_scanned", "type": "integer", "description": "Cached docs examined by locate.", "required": False},
        {"name": "passages_scanned", "type": "integer", "description": "Passages scored (capped).", "required": False},
        {"name": "found", "type": "boolean", "description": "True when a passage scored >= min_score.", "required": False},
        {"name": "top_passage", "type": "string", "description": "Highest-ranked passage text (empty when not found).", "required": False},
        {"name": "passages", "type": "list", "description": "Capped [{doc_id, passage, score, method, stance_hint, position}] rows, highest first.", "required": False},
        {"name": "grounding_params", "type": "dict", "description": "Ready-to-paste grounding_check params {op:'check', doc_id, quote, mode:'token', quote_id:'p1'} for the top passage (empty when not found).", "required": False},
        {"name": "verdict_params", "type": "dict", "description": "Ready-to-paste claim_verdict params {op:'evaluate', name, claim, evidence:[...]} built from capped passages (empty when not found).", "required": False},
        {"name": "doc_ids", "type": "list", "description": "Cached doc ids (op=list_docs).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when docs/passages/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty claim, malformed docs_json or bad min_score.", "required": False},
    ],
    "config_schema": [
        {"name": "mode", "type": "string", "label": "Passage Mode", "description": "sentence or window (default sentence).", "required": False, "default": "sentence"},
        {"name": "min_score", "type": "string", "label": "Min Score", "description": "Minimum 0-1 score to count as found (default 0.15).", "required": False, "default": "0.15"},
        {"name": "max_docs", "type": "integer", "label": "Max Docs", "description": "Maximum cached documents (1-30).", "required": False, "default": 10},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Maximum passage rows (1-60).", "required": False, "default": 12},
    ],
}
```

## Handler plan (`handler.py`)
- Class `EvidencePassageHandler(AppHandler)`; imports only
   `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
   No cross-app imports, no core edits, no file/shell/network I/O, no writes to
   other tabs.
- **State:** the cached docs are echoed into this app's own tab via `_update_tabs`
   (the `grounding_check`/`source_compare` tab-authoritative cache pattern — no
   new #115 global). An explicit `doc_state` param wins for seed/transplant;
   `op=clear` resets (or drops one `doc_id`). Harness keys trusted/injected
   (#107); caps via `ctx.get_app_config` with an in-action fallback.
- **Input:** `op=cache`/`list_docs`/`clear` and `locate` with inline `docs_json`
   accept a JSON list of `{doc_id, text}`; a non-list, a non-dict entry, an empty
   `doc_id`, or a non-numeric / out-of-range `min_score` is a clean
   `success=False` error. Text is whitespace-normalised and capped at
   `max_doc_chars` before caching; documents are capped at `max_docs`. `locate`
   requires a non-empty `claim`. URLs never appear and are never fetched.
- **Passages:** `mode=sentence` splits each doc on `(?<=[.!?])\s+` (plus newline)
   with a bounded number of segments; `mode=window` slides a `window_chars`
   window with a bounded step. Each passage is char-capped at `max_chars`.
- **Scoring:** tokenize the claim (`re.findall(r"\w+", ...)`) folded to lower case,
   drop a fixed English stopword set, keep numbers and quoted phrases as bonus
   terms. For each passage compute `coverage = matched_query_terms /
   query_terms`, plus a phrase bonus (full quoted phrase present), a number
   bonus (claim numerals present) and a cue bonus (`because|therefore|shows|
   indicates|found|concluded|reports`), minus a small negation penalty. `score`
   is the 0-1 clamp of that weighted sum; `method` is the dominant signal
   (`token_overlap|phrase|number|cue`) for inspectability. `stance_hint` is
   `contradicts` when a negation marker (`no|not|never|however|although|
   refutes`) sits within a short window of a matched term, else `supports`.
   Rank descending, drop scores below `min_score`, cap at `max_rows`.
- **Hand-off:** `grounding_params = {"op":"check","doc_id":<top doc_id>,
   "quote":<top passage>,"mode":"token","quote_id":"p1"}` ready for
   `grounding_check`. `verdict_params = {"op":"evaluate","name":<short claim
   name>,"claim":<claim>,"evidence":[{text,source,stance,confidence}...]}` built
   from the capped passages (one per doc where possible), ready for
   `claim_verdict`. Both empty when `found=false`.
- **generate_interface:** `interface.build_interface` — header
   `[evidence_passage] (label)`, `Docs: <d>  Passages: <p>  Found: <yes/no>
   Top: <score>`, capped `doc_id: <passage> [score/method/stance]` rows and a
   `Ground: <grounding_params>` hint via `output.truncate_lines` (~50 lines).
   Empty hint: `execute with {"claim":"X raised revenue","docs_json":"[{\"doc_id\":\"d1\",\"text\":\"Revenue rose 12% in Q3 because ...\"}]"}`.
- **get_action_summary:** `evidence_passage: found=<yes/no> top=<score> docs=<d> passages=<p>`.
- **Safety:** deterministic, offline, stdlib only (`json`/`re`/`unicodedata`);
   no I/O, no writes, no execution, no network (no URLs at all), no secrets;
   bounded docs/passages/rows/chars and segment/window counts. Never mutates a
   tab other than its own. No new shared helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `evidence_passage`.
2. `{"open_app":"evidence_passage","params":{}}` → READ header + "Not executed
   yet" hint.
3. `{"op":"cache","docs_json":"[{\"doc_id\":\"d1\",\"text\":\"Revenue rose 12% in Q3. The board attributed the growth to new pricing. Separately, costs fell.\"}]"}` →
   READ cached doc listed by `{"op":"list_docs"}`.
4. `{"claim":"did revenue grow and why?","mode":"sentence"}` → READ ranked
   `passages` with the "Revenue rose 12%... new pricing" sentence top, `found=true`,
   `method=token_overlap`/`cue`, and a populated `grounding_params`.
5. Paste `grounding_params` into `grounding_check` → READ the quote verified
   against `doc_id=d1`; paste `verdict_params` into `claim_verdict` → READ the
   evidence evaluated (hand-off checks).
6. Change `claim` to an unrelated topic → READ `found=false`, empty `top_passage`
   and empty hand-off params; lower `{"min_score":"0.02"}` → READ weak matches
   appear.
7. A passage containing "did not rise" → READ `stance_hint=contradicts` on that
   row. `{"mode":"window","window_chars":120}` → READ windowed rows.
8. Inline `docs_json` with `locate` (no prior cache) → READ the same ranking.
9. `{"claim":""}`, `{"docs_json":"not json"}`, `{"min_score":"1.5"}` → READ
   clean `success=False` errors.
10. `{"max_docs":1}` / `{"max_rows":1}` / `{"max_chars":40}` on a larger cache →
    READ `truncated=true` and capped rows; `{"op":"clear"}` → header reset.
11. `{"list_tabs":true}` → confirm `_update_tabs` kept a single locator tab;
    `{"close_tab":"<id>"}` → close loop.

## Owning dept: **net**
Rationale: it is the missing passage-level bridge of the research loop, beside
`grounding_check` (verify a supplied quote), `claim_extract` (mine untargeted
candidates), `relevance_score` (pre-fetch result ranking) and `source_compare`
(two-document comparison) — offline stdlib, no I/O, tab-state, no new shared
helper. Queue rank: **first in the net queue**. Net is fully built/idle (last
build `provenance_check`, 2026-11-18); every existing research app assumes the
agent already holds the right passage, so agents still re-read whole cached
documents and hand-copy quotes every turn. Distinct from `grounding_check`
(no discovery) and `claim_extract` (no specific claim to answer).
