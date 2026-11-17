# Proposal: `claim_extract` (net)

Status: accepted by gate (2026-11-17) — built by dept/net and merged to main by gate (2026-11-17); live in `apps/claim_extract/`. See `proposals/README.md`.

## Purpose (the weakness)
The research loop is `web_search` → `fetch_url` → `html_to_text` →
`source_notebook` → `evidence_matrix` → (`stage_digest`). The first three stages
get the agent **clean text**, but then the loop stalls on a manual step: the
agent must re-read a long document on every turn to pick the few sentences worth
recording in `source_notebook`. That burns context repeatedly (VISION.md:
"every wasted token ... is paid on EVERY turn") and agents mine the same document
inconsistently — one turn it quotes a statistic, the next it skips it.

`evidence_matrix` (pending) tells the agent whether recorded claims conflict and
which questions are unanswered, but it does **not** help find candidate claims
in the first place. `html_to_text` removes markup, it does not rank content.
`source_notebook` stores claims, it does not propose them.

`claim_extract` is a bounded, deterministic **candidate-claim miner**: it
sentence-splits clean text, scores each sentence with simple, inspectable
signals (query/keyword overlap, numbers + units, citation markers,
hedge/contradiction cues, position, boilerplate penalty), deduplicates, and
emits a capped ranked list of `{text, score, why, index}` rows. The agent (or a
human stepping in) picks rows to add to `source_notebook`/`evidence_matrix`
instead of re-reading the whole document. No I/O in the offline path (explicit
`text`); an optional read-only live-tab read via the already-accepted
`apps/_lib/tabs.py` helper (with offline fallback) lets it mine a fetched tab
directly. Tab-state only, fully human-observable, extension-only.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "claim_extract",
    "name": "Claim Extract",
    "description": (
        "Mine ranked candidate claims/quotes from clean text with inspectable "
        "heuristics (query/keyword overlap, numbers, citation markers, hedge "
        "cues, dedupe). Bounded, tab-state only, no I/O; feeds source_notebook "
        "and evidence_matrix so research loops stop re-reading whole documents."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "⛏️",
    "parameters": [
        {"name": "text", "type": "string", "description": "Clean text to mine (e.g. html_to_text output). Offline path.", "required": False, "default": ""},
        {"name": "tab_ref", "type": "string", "description": "Optional tab_label/app_id of an open tab whose stored text to read (needs _lib/tabs.py).", "required": False, "default": ""},
        {"name": "source", "type": "string", "description": "Source label stamped on each claim (URL or short title).", "required": False, "default": ""},
        {"name": "query", "type": "string", "description": "Research query whose terms boost overlapping sentences.", "required": False, "default": ""},
        {"name": "keywords", "type": "string", "description": "Comma-separated must-find terms that boost/require a sentence.", "required": False, "default": ""},
        {"name": "dedupe", "type": "boolean", "description": "Collapse near-duplicate sentences (normalised text).", "required": False, "default": True},
        {"name": "max_claims", "type": "integer", "description": "Max claim rows returned (cap 40).", "required": False, "default": 12},
        {"name": "max_sentence_chars", "type": "integer", "description": "Skip/truncate sentences longer than this (cap 1000).", "required": False, "default": 400},
        {"name": "max_chars", "type": "integer", "description": "Cap on input text scanned (cap 60000).", "required": False, "default": 20000},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when claims were mined.", "required": True},
        {"name": "claims", "type": "list", "description": "Capped [{text, score, why, index}] rows, ranked by score.", "required": False},
        {"name": "claim_count", "type": "integer", "description": "Rows returned after caps/dedupe.", "required": False},
        {"name": "considered", "type": "integer", "description": "Sentences scored before caps.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "Whether input/claims/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty text or unresolved tab_ref.", "required": False},
    ],
    "config_schema": [
        {"name": "max_claims", "type": "integer", "label": "Max Claims", "description": "Default claim cap (1-40).", "required": False, "default": 12},
        {"name": "min_sentence_chars", "type": "integer", "label": "Min Sentence Chars", "description": "Drop sentences shorter than this (10-200).", "required": False, "default": 40},
        {"name": "max_chars", "type": "integer", "label": "Max Input Chars", "description": "Default scan cap (1000-60000).", "required": False, "default": 20000},
    ],
}
```

## Handler plan (`handler.py`)
- Class `ClaimExtractHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  No cross-app imports, no core edits, no new shared helper.
- **Input:** use explicit `text`; if `tab_ref` is set and the accepted
  `apps/_lib/tabs.py` helper (or `ctx.list_open_tabs`) is available, read the
  matching open tab's stored text/content as a fallback source. If neither the
  helper nor text is available → clean `success=False, error`; never duck-type
  core internals beyond the existing accepted fallback pattern.
- **Mine:** cap input with `output.truncate_text(max_chars)`; sentence-split on
  `.!?` + newlines; drop sentences under `min_sentence_chars` or over
  `max_sentence_chars`. Score each sentence (integer, explainable):
  +2 per query term present, +2 per keyword present, +2 if a number/unit regex
  matches, +2 for a citation marker (`[1]`, `(2020)`, `et al.`), +1 for a
  hedge/contradiction cue (`however`, `but`, `despite`, `suggests`, `may`,
  `significant`), +1 for early position; −3 for boilerplate (`cookie`,
  `subscribe`, `sign up`, `all rights reserved`). `why` = joined short reason
  tags (e.g. `query+number+citation`).
- **Dedupe/rank:** when `dedupe`, collapse sentences with equal normalised text
  (lowercase, whitespace collapsed), keeping the highest score; sort by score
  desc then original index; cap `max_claims`; set `truncated` if anything was
  capped. Deterministic — no model calls.
- **State:** store the last result under this app's own tab via `_update_tabs`
  (same pattern as `html_to_text`/`source_notebook`) so it survives the
  per-turn context rebuild. Per-agent, per-tab; no shared mutable state.
- **generate_interface:** `interface.build_interface` — header
  `[claim_extract] (label)`, `source`/query line, `N claims from M considered`,
  then a compact `#n [score] (why) text` preview via `output.truncate_lines`
  (cap ~40 lines). Empty hint:
  `execute with {"text": "...", "query": "..."}`.
- **get_action_summary:** `claim_extract: <source> -> N claims from M (truncated?)`.
- **Safety:** read-only, deterministic, no network/filesystem/code execution,
  no secrets; all inputs/caps bounded. Reuses accepted `_lib/tabs.py` read when
  present (offline fallback) — no new shared helper needed.

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `claim_extract`.
2. `{"open_app": "claim_extract", "params": {}}` → READ context: header +
   "Not executed yet" hint.
3. `{"command": "execute", "app_id": "claim_extract", "action": {"text": "In 2023 a study [1] found X rose 40%. Cookies help us. However, a 2024 follow-up suggests Y.", "query": "study X", "source": "src-A"}}`
   → READ ranked `#n [score] (why) text` rows; the number/citation/hedge
   sentences score above the boilerplate line.
4. Repeat with a duplicated sentence → READ (with `dedupe`) a single deduped
   row; with `dedupe=false` → two rows.
5. `{"max_claims": 2}` on a longer text → READ `truncated=true` and 2 rows.
6. `{"tab_ref": "<label>"}` pointing at an open fetched-text tab → READ mined
   rows (if the helper is unavailable, READ the clean "no text available"
   error — offline path still works).
7. `{"text": ""}` → READ clean `success=False` error, result unchanged;
   `{"list_tabs": true}` → confirm `_update_tabs` kept a single tab;
   `{"close_tab": "<id>"}` → close loop.

## Owning dept: **net**
Rationale: it is an upstream stage of the research loop beside `html_to_text`
(text cleanup) and `source_notebook` (evidence storage), is stdlib-only, and
needs no new shared dependency (it uses the already-accepted `_lib/tabs.py`
read when available). Queue rank: **second in the net queue** — keep
`evidence_matrix` first (the accepted synthesis/stop-condition layer);
`claim_extract` is the mining step that supplies it and `source_notebook` with
candidate claims, so the two together close the research loop's biggest
remaining manual gap.
