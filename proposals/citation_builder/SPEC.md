# Proposal: `citation_builder` (net)

Status: accepted by gate (2026-11-18) — built by dept/net (commit 09245da) and merged to main by gate (2026-11-18, merge 98f4af4); live in `apps/citation_builder/`, checked off in `BATCH-QUEUE.md` and listed in README (125 apps). net-check #7158 per-app CHECK PASS (both build/net apps contract-compliant, manifests parse, app_id==dir, handler contract OK, owned-paths clean; standalone open→execute→READ-context observation: first build refs=3 cited=2 uncited=1 ready=False, dedupe of utm mirror + overlap link → uncited=0 ready=True, refs_block + handoffs emitted, set/get/list/clear state round-trip; sim EXIT=0, 569 observation blocks, both apps auto-discovered, no handler exceptions; scheduler verifier recorded no verifier session — mechanical false-FAIL tooling noise); gate's post-merge `python3 tests/sim_observe.py` (exit 0, all 125 manifests OK, 125-app catalog incl. citation_builder; full session start / catalog / open→execute→close / write→read roundtrip / terminal echo / garbage feedback all observed, OBSERVE SESSION COMPLETE) is the final proof. See `proposals/README.md`.

## Purpose (the weakness)

The research loop can plan queries, fetch and dedupe sources, appraise credibility,
extract and weigh claims, and draft and gate an answer — but it has **no producer
for the references section**:

1. **The answer stack verifies prose; nobody builds its citation map.**
   `answer_seed` / `answer_outline` / `answer_draft` compose the narrative,
   `answer_review` / `grounding_check` / `provenance_check` score or verify it,
   and `claim_extract` / `claim_verdict` judge claims. None emits a numbered
   `[n] → source` map or a ready-to-paste references block. The last mile —
   "which source supports this sentence" — is pure improvisation.
2. **Attribution is re-derived every turn.** With context rebuilt each turn,
   the agent re-walks source tabs, re-numbers footnotes and re-formats URLs by
   hand (VISION.md lens #3). A small local model drops the URL, cites one vendor
   page under two labels (`?utm_source=a` vs `?utm_source=b`), or leaves a claim
   with no source at all — and nothing reports that gap.
3. **The verifiers cannot check what was never produced.** `provenance_check`
   and `grounding_check` are given prose plus provenance and check fidelity; they
   have no citation map to test for "claim has no citation" or "citation points
   at a source that was never read", so a missing reference is invisible until
   a human reads the answer.
4. **No human-inspectable bibliography in the simulator.** A person stepping in
   sees an answer and a pile of source tabs, but no compact claim → `[n]` →
   title/URL/date table showing which claims are uncited and which sources were
   fetched but never used — the human-drivability rule fails exactly at the
   final deliverable.

`citation_builder` is a deterministic, offline **reference-list / citation-map
builder** for the research loop. From a capped `sources_json` list
(`{id?, title?, url?, publisher?, date?, type?, quote?, claim_ids?}` — the
`source_notebook` / `evidence_matrix` shape) and an optional `claims_json` list
(`{id, text, source_ids?}` — the `answer_seed` / `claim_extract` shape), it
normalizes and dedupes sources (strip tracking params/fragments, lowercase host,
fallback to normalized title or explicit id), assigns stable `[n]` numbers by
first claim use (or first appearance), resolves each claim to sources via explicit
`source_ids` or a documented token-overlap heuristic (never a fabricated source),
and emits capped `references`, `citations`, `uncited_claims`, `unused_sources`
and `incomplete` rows, a `refs_block`, a `ready` flag and ready-to-paste
`answer_draft` / `answer_review` / `provenance_check` / `web_search` params.
`op=build` scores supplied data; `list` / `clear` manage named bibliographies in
tab state. Stdlib `json`/`re`/`collections`/`urllib.parse`, offline (never fetches
a URL), tab-state, no network/file/shell I/O, no execution — it only reasons over
supplied metadata and emits params.

Distinct from `source_notebook` (raw notes, no numbering), `source_dedup`
(dedupes candidates for search, not a numbered answer bibliography),
`provenance_check` / `grounding_check` (verify given output, never build a
reference list), `answer_seed` / `answer_outline` / `answer_draft` /
`answer_review` (prose and structure, no citation map), `claim_extract` /
`claim_verdict` (claims, not references), `source_rank` / `source_appraisal`
(per-source scores, no claim linkage) and `web_search` (fetches URLs). No new
shared helper.

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "citation_builder",
    "name": "Citation Builder",
    "description": (
        "Deterministic offline reference-list / citation-map builder for the "
        "research loop: dedupe a capped source set by normalized URL/title/id, "
        "number references by first claim use, map claims to [n] via explicit "
        "source_ids or a documented token-overlap heuristic, flag uncited "
        "claims / unused sources / missing metadata, and emit a refs_block plus "
        "ready-to-paste answer_draft / answer_review / provenance_check / "
        "web_search params. Stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "📚",
    "parameters": [
        {"name": "op", "type": "string", "description": "build|list|clear (default build). build scores supplied sources/claims; list re-reads a stored bibliography; clear resets it.", "required": False, "default": "build", "enum": ["build", "list", "clear"]},
        {"name": "name", "type": "string", "description": "Bibliography name for build/list/clear (default 'default').", "required": False, "default": "default"},
        {"name": "sources_json", "type": "string", "description": "JSON list of {id?,title?,url?,publisher?,date?,type?,quote?,claim_ids?} (source_notebook/evidence_matrix shape). JSON string or native list accepted.", "required": False, "default": "[]"},
        {"name": "claims_json", "type": "string", "description": "JSON list of {id,text,source_ids?} (answer_seed/claim_extract shape). When empty, sources are numbered in first-appearance order and citations stay empty.", "required": False, "default": "[]"},
        {"name": "style", "type": "string", "description": "numbered|footnote|author_date refs_block format (default numbered).", "required": False, "default": "numbered", "enum": ["numbered", "footnote", "author_date"]},
        {"name": "dedupe_by", "type": "string", "description": "url|title|id dedupe key, in that priority order with fallback (default url).", "required": False, "default": "url", "enum": ["url", "title", "id"]},
        {"name": "strip_params", "type": "string", "description": "Comma-separated query params/fragments stripped before URL dedupe (default tracking utm_* + fragment).", "required": False, "default": "utm_source,utm_medium,utm_campaign,utm_term,utm_content,#"},
        {"name": "min_overlap", "type": "integer", "description": "Min shared ≥4-char word tokens between claim text and source title/quote for a heuristic link (1-6, default 2). Only used when source_ids is absent.", "required": False, "default": 2},
        {"name": "max_sources", "type": "integer", "description": "Max sources consumed (1-40, default 20).", "required": False, "default": 20},
        {"name": "max_claims", "type": "integer", "description": "Max claims consumed (1-40, default 20).", "required": False, "default": 20},
        {"name": "max_refs", "type": "integer", "description": "Max numbered references emitted (1-40, default 20).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per label/title/reason/hint char cap (1-500, default 200).", "required": False, "default": 200},
        {"name": "state_json", "type": "string", "description": "Capped JSON seed/transplant of the bibliography registry; wins over tab state when supplied.", "required": False},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op ran (uncited claims / incomplete metadata are valid results).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "name", "type": "string", "description": "Bibliography name used/affected.", "required": False},
        {"name": "source_count", "type": "integer", "description": "Sources consumed after caps.", "required": False},
        {"name": "claim_count", "type": "integer", "description": "Claims consumed after caps.", "required": False},
        {"name": "ref_count", "type": "integer", "description": "Numbered references emitted.", "required": False},
        {"name": "cited_claim_count", "type": "integer", "description": "Claims linked to >=1 reference.", "required": False},
        {"name": "uncited_count", "type": "integer", "description": "Claims with no resolvable source.", "required": False},
        {"name": "unused_count", "type": "integer", "description": "Retained sources never cited by a claim.", "required": False},
        {"name": "incomplete_count", "type": "integer", "description": "Cited references missing title/url/date metadata (never fabricated).", "required": False},
        {"name": "ready", "type": "boolean", "description": "True when >=1 claim, no uncited claim and no incomplete cited reference.", "required": True},
        {"name": "references", "type": "list", "description": "Capped [{n,source_id,label,url,publisher,date,used_by_claims,complete}] rows.", "required": False},
        {"name": "citations", "type": "list", "description": "Capped [{claim_id,claim_text,refs:[n,...],via}] rows; via=explicit|overlap.", "required": False},
        {"name": "uncited_claims", "type": "list", "description": "Capped [{claim_id,text,reason}] rows — never a guessed source.", "required": False},
        {"name": "unused_sources", "type": "list", "description": "Capped [{source_id,title,url}] rows (fetched but not cited).", "required": False},
        {"name": "incomplete", "type": "list", "description": "Capped [{n,missing:[field,...],reason}] rows for cited references.", "required": False},
        {"name": "refs_block", "type": "string", "description": "Ready-to-paste capped references text in the chosen style.", "required": False},
        {"name": "draft_hint", "type": "string", "description": "Ready-to-paste answer_draft params including the refs_block appendix.", "required": False},
        {"name": "review_hint", "type": "string", "description": "Ready-to-paste answer_review params with citation fields to check.", "required": False},
        {"name": "provenance_hint", "type": "string", "description": "Ready-to-paste provenance_check params pairing claim ids with source ids.", "required": False},
        {"name": "search_hint", "type": "string", "description": "Ready-to-paste query_planner / web_search params to find a source for uncited claims.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when sources/claims/refs/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, empty sources, bad op/style/dedupe/caps.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that built the bibliography (runner-injected).", "required": False},
        {"name": "state_json", "type": "string", "description": "Full capped bibliography registry; pass back via state_json for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "style", "type": "string", "label": "Refs Style", "description": "numbered|footnote|author_date.", "required": False, "default": "numbered"},
        {"name": "dedupe_by", "type": "string", "label": "Dedupe Key", "description": "url|title|id.", "required": False, "default": "url"},
        {"name": "max_sources", "type": "integer", "label": "Max Sources", "description": "Maximum sources consumed (1-40).", "required": False, "default": 20},
        {"name": "max_claims", "type": "integer", "label": "Max Claims", "description": "Maximum claims consumed (1-40).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per label/title/reason char cap (1-500).", "required": False, "default": 200},
    ],
}
```

## Handler plan (`handler.py`)

- Class `CitationBuilderHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`/`collections`/`urllib.parse`. No cross-app imports, no core
  edits, no network/file/shell I/O, no execution — the `url` values are strings
  to normalize only, never fetched.
- **State:** named bibliographies + last report live in this app's own tab via
  `_update_tabs` (tab-authoritative — no module global, no #115 instance);
  `state_json` is an explicit seed/transplant for self-tab read-back (the
  `replan` / `repo_map` pattern). `op=list` re-reads via the injected context,
  `op=clear` resets. Harness keys trusted; caps/style/dedupe via
  `ctx.get_app_config` (`_app_config_from`) with in-action fallback.
- **Decode & normalize (deterministic):** `sources_json` / `claims_json` /
  `state_json` accept a JSON string or an already-decoded list/dict. `urlsplit`
  → lowercase scheme/host, drop the configured tracking params and fragment,
  drop trailing slash; `dedupe_by=title` falls back to normalized lowercase
  whitespace-collapsed title, `id` to the explicit id. Keep the first occurrence
  of each key, merge later `claim_ids` into `used_by_claims`. All loops bounded
  by `max_sources` / `max_claims` / `max_refs`.
- **Number & link:** assign `[n]` by first claim use in claim order (explicit
  `source_ids` first, then a token-overlap heuristic: shared ≥`min_overlap`
  lowercase word tokens of length ≥4 between `claim.text` and source
  `title`/`quote`), then number any remaining retained sources in first-appearance
  order. `citations.via` records `explicit` or `overlap`; a heuristic hit is a
  documented possibility, never a fabricated source — no overlap means the claim
  goes to `uncited_claims` with a fixed reason, never a guessed `[n]`.
- **Quality flags & handoffs:** a cited reference missing `title`/`url`/`date`
  goes to `incomplete` with `missing:[field,...]` (no invented metadata;
  placeholder `<missing title>` only in the rendered row). Retained-but-uncited
  sources go to `unused_sources`. `ready = claim_count>0 and uncited_count==0 and
  incomplete_count==0`. `refs_block` renders in the chosen style, capped;
  `draft_hint` appends it to an `answer_draft` payload, `review_hint` to an
  `answer_review` payload, `provenance_hint` pairs claim ids with source ids for
  `provenance_check`, and `search_hint` feeds uncited claim text to
  `query_planner` / `web_search` (a search REQUEST, never a fabricated source).
- **generate_interface:** `interface.build_interface` — header `[citation_builder]
  (label)`, line `Sources: <s>  Claims: <c>  Refs: <r>  Uncited: <u>  Unused: <x>
  Ready: <bool>`, capped `[<n>] <label> <url>` reference rows, capped
  `Uncited:` / `Unused:` / `Incomplete:` / `Next:` lines via
  `output.truncate_lines` (~50 lines). Empty hint: `execute with
  {"sources_json":[{id,title,url}],"claims_json":[{id,text,source_ids}]}`.
- **get_action_summary:** `citation_builder: <op> -> refs=<r> claims=<c> uncited=<u> ready=<bool>`.
- **Safety:** deterministic, tab-state only, read-only on other tabs, no
  network (URLs are data), no file/shell I/O, no execution, no secrets; bounded
  sources/claims/refs/rows/chars; never mutates or runs another app, never
  invents a source or metadata. No new shared helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)

1. `python main.py -s` → select agent → install/enable `citation_builder`,
   `source_notebook`, `answer_draft`, `answer_review`, `provenance_check`,
   `query_planner`, `web_search`.
2. `{"open_app":"citation_builder","params":{}}` → READ header + "provide
   sources_json" hint.
3. `build` three sources (`{id:s1,url:https://ex.org/a,title:Alpha,...}`,
   `s2`Beta, `s3`Gamma) and three claims where c1→[s1], c2→[s2,s3] and c3 has
   no `source_ids` → READ `source_count=3`, `ref_count=3`, `cited_claim_count=2`,
   `uncited_count=1`, `references` with stable `[1..3]`, `citations` rows with
   `via=explicit`, `uncited_claims` naming c3, and `ready=false`.
4. READ `refs_block`; paste into `answer_draft` → READ accepted with an Appendix
   References section. READ `review_hint`; paste into `answer_review` → READ
   accepted citation-check fields. READ `provenance_hint`; paste into
   `provenance_check` → READ accepted claim↔source pairs. READ `search_hint`;
   paste into `query_planner` → READ a query for c3.
5. Add a fourth source `s4` with the same URL as `s1` but `?utm_source=x#frag` →
   READ one merged reference for s1 (`ref_count` unchanged, `used_by_claims`
   merged), not a duplicate; `dedupe_by=title` with two same-title sources →
   READ the same merge.
6. Supply c3 with `text` sharing ≥2 ≥4-char tokens with s3's `quote` but no
   `source_ids` → READ a `citations` row with `via=overlap` and `uncited_count`
   dropping by one; raise `min_overlap=6` → READ it back in `uncited_claims`
   (never a fabricated link).
7. `style=footnote` and `style=author_date` → READ the `refs_block` format change
   (`[^n]` / `Label (date). Title.`). Mark s2 with no `url`/`date` → READ an
   `incomplete` row listing `missing:["url","date"]`, the placeholder in the
   rendered reference and `ready=false`.
8. Edge/error: malformed `sources_json`/`claims_json`, empty sources, bad
   `op`/`style`/`dedupe_by`/`max_*` → each READ a clean `success=False`;
   `max_sources=2`, `max_claims=1`, `max_refs=1`, `max_chars=6` → READ
   `truncated=true`.
9. `list` → READ the stored bibliography re-read from the tab; `clear` → READ
   empty; `{"list_tabs":true}` → confirm a single citation_builder tab;
   `{"close_tab":"<id>"}` → close it.

## Owning dept: **net**

Rationale: it is the missing *attribution producer* of the research loop, beside
the claim/answer/provenance apps net already owns — offline, deterministic,
tab-state, stdlib, no I/O (URLs are never fetched), no execution, no new shared
helper, emits params only. Queue rank: **second in the net queue**, behind the
pending `source_appraisal` line (credibility appraisal decides which sources to
trust; this app turns the trusted set into the answer's references, so it is the
complementary final-mile producer and both are far cheaper than re-deriving
attribution by eye each turn — VISION.md lens #3). It does not overlap
`source_notebook` (raw notes), `source_dedup` (search dedup), `source_rank` /
`source_appraisal` (per-source scores), `provenance_check` / `grounding_check`
(verify given output), `answer_seed` / `answer_outline` / `answer_draft` /
`answer_review` (prose and structure), `claim_extract` / `claim_verdict` (claims,
not references) or `web_search` (fetches). Proposed by ideate 2026-11-18.
