# Proposal: `source_appraisal` (net)

Status: accepted by gate (2026-11-18) — built by dept/net (commit bdc4fe5) and merged to main by gate (2026-11-18, merge 98f4af4); live in `apps/source_appraisal/`, checked off in `BATCH-QUEUE.md` and listed in README (125 apps). net-check #7158 per-app CHECK PASS (both build/net apps contract-compliant, manifests parse, app_id==dir, handler contract OK, owned-paths clean; standalone open→execute→READ-context observation: success=True, appraise/add_doc/get/list_docs/clear state round-trip, credibility tiers + single-vendor flag + handoff hints; sim EXIT=0, 569 observation blocks, both apps auto-discovered, no handler exceptions; scheduler verifier recorded no verifier session — mechanical false-FAIL tooling noise); gate's post-merge `python3 tests/sim_observe.py` (exit 0, all 125 manifests OK, 125-app catalog incl. source_appraisal; full session start / catalog / open→execute→close / write→read roundtrip / terminal echo / garbage feedback all observed, OBSERVE SESSION COMPLETE) is the final proof. See `proposals/README.md`.

## Purpose (the weakness)

The research loop is strong at finding, deduplicating, ranking and verifying
sources, but it is **blind to source bias and conflicts of interest** — it judges
a document by its metadata, never by what it says about itself:

1. **`source_rank` scores the envelope, not the content.** HTTPS, `.gov`/`.edu`,
   a trusted-domain allowlist and freshness are good *priority* cues, but a
   vendor product page with a pristine domain and a 2026 date scores high and
   flows into `evidence_matrix` / `claim_verdict` as neutral corroboration.
   Nothing reads the text for "sponsored by", "our product", "buy now" or
   superlative marketing density.
2. **Corroboration can be an illusion.** `source_dedup` collapses *content*
   mirrors and `source_diversity` balances domains/outlets/years, but two
   press releases from the same vendor under two URLs count as two independent
   sources. No app checks whether the "independent" sources share an
   organization (single-vendor corroboration).
3. **The safety scanners cover other threats.** `prompt_injection_scan` detects
   adversarial instructions, `generality_audit` checks scope, `temporal_audit`
   checks dates, `provenance_check` follows citation lineage — none of them
   emits a *credibility tier / caveat* that a downstream `claim_verdict` or
   `answer_draft` can actually honor.
4. **The caveat is re-derived every turn.** Because nothing stores the appraisal,
   the agent re-reads each fetched page and re-decides "can I trust this?" on
   every context rebuild (VISION.md lens #3 — every wasted token is paid on
   EVERY turn), and usually just skips the question.

`source_appraisal` is a deterministic, offline **source-type and
conflict-of-interest appraiser** for the research loop. Given a capped doc
registry (`add_doc` caches bounded cleaned text from `html_to_text` per `doc_id`,
or `docs_json` supplies it inline) plus an optional declared `org` per source,
it runs fixed, case-insensitive signal tables for **source type** (peer-reviewed,
institutional, vendor/product, press release, blog/forum, news), **COI /
disclosure** ("sponsored by", "funded by", "affiliate", "disclosure") and
**promotional language** (superlatives + calls-to-action → density per 1000
words), then emits capped `{doc_id, source_type, coi_signals, type_signals,
promo_density, credibility, independence, caveats, reason}` rows, per-tier
counts, a `single_vendor_corroboration` flag, and ready-to-paste
`claim_verdict` / `source_rank` / `answer_draft` / `web_search` handoffs.
`op=appraise` scores supplied data; `add_doc`/`list_docs`/`get`/`clear` manage
the registry. Stdlib `json`/`re`/`collections`, tab-state, no network/file/shell
I/O — it only reasons over text the agent already fetched and emits params.

Distinct from `source_rank` (metadata authority/freshness score, no document
content or COI scan), `prompt_injection_scan` (adversarial instructions, not
persuasion/bias), `generality_audit` (claim scope), `temporal_audit` (dates),
`provenance_check` (citation lineage), `source_dedup` (content identity),
`source_diversity` (outlet balance) and `grounding_check` (quote fidelity).
No new shared helper.

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "source_appraisal",
    "name": "Source Appraisal",
    "description": (
        "Deterministic offline source-bias / conflict-of-interest appraiser for "
        "the research loop: classify source type, detect COI/disclosure and "
        "promotional-language density over cleaned document text, flag "
        "single-vendor corroboration, emit a credibility tier with caveats and "
        "ready-to-paste claim_verdict / answer_draft / web_search handoffs. "
        "Stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "⚖️",
    "parameters": [
        {"name": "op", "type": "string", "description": "appraise|add_doc|list_docs|get|clear (default appraise). appraise scores docs_json or the cached registry.", "required": False, "default": "appraise", "enum": ["appraise", "add_doc", "list_docs", "get", "clear"]},
        {"name": "docs_json", "type": "string", "description": "JSON list of {doc_id?,title?,url?,org?,text?} docs to appraise inline (html_to_text output shape). A JSON string is also accepted.", "required": False, "default": "[]"},
        {"name": "doc_id", "type": "string", "description": "Document id for add_doc/get/clear.", "required": False, "default": ""},
        {"name": "text", "type": "string", "description": "Cleaned document text for add_doc, or a single inline doc for appraise when docs_json is empty.", "required": False, "default": ""},
        {"name": "title", "type": "string", "description": "Optional source title stored with the cached doc.", "required": False, "default": ""},
        {"name": "url", "type": "string", "description": "Optional source URL stored with the cached doc (used for a domain-type hint).", "required": False, "default": ""},
        {"name": "org", "type": "string", "description": "Optional declared organization/publisher; two docs with the same normalized org never count as independent corroboration.", "required": False, "default": ""},
        {"name": "promo_threshold", "type": "number", "description": "Promotional hits per 1000 words at/above which a doc is flagged promotional (0-100, default 6).", "required": False, "default": 6},
        {"name": "max_docs", "type": "integer", "description": "Max cached docs / docs appraised per call (1-30, default 12).", "required": False, "default": 12},
        {"name": "max_rows", "type": "integer", "description": "Max rows per output list (1-40, default 12).", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "description": "Per caveat/reason/snippet/hint char cap (1-500, default 200).", "required": False, "default": 200},
        {"name": "state_json", "type": "string", "description": "Capped JSON seed/transplant of the doc registry; wins over tab state when supplied.", "required": False},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op ran (a low-credibility appraisal is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "doc_count", "type": "integer", "description": "Documents appraised / cached.", "required": False},
        {"name": "tier_counts", "type": "object", "description": "Counts by credibility tier {independent_primary, institutional, commercial, promotional, unknown}.", "required": False},
        {"name": "results", "type": "list", "description": "Capped [{doc_id,source_type,coi_signals,type_signals,promo_density,credibility,independence,caveats,reason}] rows.", "required": False},
        {"name": "low_credibility", "type": "list", "description": "Capped doc_ids whose credibility is low/promotional.", "required": False},
        {"name": "single_vendor_corroboration", "type": "boolean", "description": "True when >1 appraised doc shares the only declared org/registrable domain.", "required": False},
        {"name": "independent_sources", "type": "integer", "description": "Count of appraised docs rated independent and high-credibility.", "required": False},
        {"name": "verdict_hint", "type": "string", "description": "Ready-to-paste claim_verdict evidence params with a lowered confidence/caveat for low-credibility sources.", "required": False},
        {"name": "answer_hint", "type": "string", "description": "Ready-to-paste answer_draft hedge guidance (attribute/hedge promotional or single-vendor claims).", "required": False},
        {"name": "search_hint", "type": "string", "description": "Ready-to-paste web_search / query_planner.add params to find independent corroboration when none exists.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when docs/rows/chars/text were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, empty doc, bad cap/threshold or unknown op.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the appraisal (runner-injected).", "required": False},
        {"name": "state_json", "type": "string", "description": "Full capped JSON doc registry; pass back via state_json for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "promo_threshold", "type": "number", "label": "Promo Threshold", "description": "Promotional hits per 1000 words that flag a doc (0-100).", "required": False, "default": 6},
        {"name": "max_docs", "type": "integer", "label": "Max Docs", "description": "Maximum docs cached/appraised per call (1-30).", "required": False, "default": 12},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Maximum rows per output list (1-40).", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per caveat/reason/hint char cap (1-500).", "required": False, "default": 200},
    ],
}
```

## Handler plan (`handler.py`)

- Class `SourceAppraisalHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`/`collections`. No cross-app imports, no core edits, no
  network/file/shell I/O — it only reasons over supplied/cached text and emits
  params.
- **State:** the doc registry lives in this app's own tab via `_update_tabs`
  (tab-authoritative — no module global, no #115 instance); `state_json` is an
  explicit seed/transplant for self-tab read-back (the `grounding_check` doc
  cache pattern). `add_doc` caches a bounded cleaned text per `doc_id`;
  `list_docs`/`get`/`clear` inspect; `appraise` reads `docs_json` or the registry.
  Harness keys trusted; caps/threshold via `ctx.get_app_config`
  (`_app_config_from`) with in-action fallback.
- **Deterministic signal tables (fixed, documented, case-insensitive,
  word-boundary regex):** `source_type` signals — peer_reviewed (`doi`,
  `journal`, `abstract`, `methods`, `et al`), institutional (`.gov`/`.edu` URL,
  `official statistics`, `published by`), vendor_product (`pricing`, `our
  product`, `sign up`, `buy`, `request a demo`), press_release (`press release`,
  `for immediate release`, `media contact`), blog_forum (`posted by`, `comment`,
  `reddit`), news (`according to`, `reported by`); `coi_signals` — `sponsored
  by`, `funded by`, `conflict of interest`, `affiliate`, `paid for by`,
  `disclosure`, `in partnership with`; `promo_signals` — superlatives (`best`,
  `leading`, `revolutionary`, `world-class`, `unbeatable`, `cutting-edge`) and
  CTAs (`buy now`, `get started`, `contact us`, `act now`). All matches deduped,
  snippet-compacted and char-capped.
- **Scoring (deterministic):** `promo_density = promo_hits * 1000 /
  max(word_count, 1)`. Credibility tier precedence: a COI signal caps a doc at
  `commercial` unless it also rates institutional with zero promo; vendor or
  press_release type with `promo_density >= promo_threshold` → `promotional`
  (low); peer_reviewed / institutional with no COI and low promo →
  `independent_primary` / `institutional` (high); otherwise `unknown` (never a
  guessed high tier). `independence` is false for promotional/COI docs.
  `single_vendor_corroboration` = more than one appraised doc and all declared
  `org` values normalize to one nonempty org (or one registrable domain when
  only URLs are given); docs with no org are ignored for that check, never
  assumed independent.
- **Handoffs:** `verdict_hint` = ready-to-paste `claim_verdict` evidence rows with
  confidence lowered and the caveat attached for low-credibility sources;
  `answer_hint` = an `answer_draft` hedge/attribute sketch; `search_hint` = a
  `web_search` / `query_planner.add_query` request for independent sources when
  `independent_sources == 0`. All handoffs are requests/guidance, never a
  fabricated verdict.
- **generate_interface:** `interface.build_interface` — header
  `[source_appraisal] (label)`, line `Docs: <d>  High: <h>  Low: <l>  Independent: <i>  Single-vendor: <bool>`,
  capped `<doc_id> <tier> (<type>) promo=<density> <caveat>` rows, capped
  `Caveats:` / `Next:` lines via `output.truncate_lines` (~50 lines). Empty
  hint: `execute with {"docs_json":[{doc_id,text,org?}]}`.
- **get_action_summary:**
  `source_appraisal: <op> -> docs=<d> high=<h> low=<l> single_vendor=<bool>`.
- **Safety:** deterministic, tab-state only, read-only on other tabs, no
  network/file/shell I/O, no execution, no secrets; bounded docs/rows/chars/
  text; never mutates or runs another app, never invents a source type or
  credibility tier not backed by a matched signal. No new shared helper (reuses
  `interface`/`output`).

## Simulator test steps (observe, don't assert)

1. `python main.py -s` → select agent → install/enable `source_appraisal`,
   `html_to_text`, `claim_verdict`, `source_rank`, `answer_draft`, `web_search`,
   `query_planner`.
2. `{"open_app":"source_appraisal","params":{}}` → READ header + "provide
   docs_json" hint.
3. `add_doc` a vendor page with text containing "our product", "buy now",
   "best-in-class", "sponsored by Acme" and `org="Acme"` → READ cached;
   `list_docs` → READ it; `appraise` on the registry → READ `source_type`
   vendor/press-release, COI signal, high `promo_density`, `credibility=low`,
   `independence=false`, a `low_credibility` entry and a cavated `reason`.
4. `add_doc` a `.gov`/peer-reviewed doc ("published by", "methods", no promo)
   with `org="NIH"` → `appraise` → READ `credibility=high`,
   `source_type=independent_primary/institutional`, empty COI,
   `independent_sources` incremented.
5. Appraise the Acme vendor doc twice under two `doc_id`s with the same `org`
   → READ `single_vendor_corroboration=true` and no independent credit for the
   pair; change one `org` → READ the flag clear.
6. READ `verdict_hint`; paste into `claim_verdict` → READ accepted with the
   lowered confidence/caveat. READ `answer_hint`; paste into `answer_draft` →
   READ accepted hedge guidance. With only low-credibility sources, READ
   `search_hint`; paste into `web_search` / `query_planner.add_query` → READ
   accepted params.
7. `appraise` with inline `docs_json` and no cache → READ the same deterministic
   result as the cached path (offline parity).
8. Edge/error: malformed `docs_json`, empty doc, bad `promo_threshold`/
   `max_docs`/`max_rows`/`max_chars`, unknown op → each READ a clean
   `success=False`; long text + `max_chars=6`, `max_docs=1` → READ
   `truncated=true`.
9. `get` one doc → READ its cached appraisal; `clear` → READ empty;
   `{"list_tabs":true}` → confirm a single source_appraisal tab;
   `{"close_tab":"<id>"}` → close it.

## Owning dept: **net**

Rationale: it is the missing *credibility* layer of the research loop, beside
`source_rank`, `source_dedup`, `source_diversity` and the safety scanners —
offline, deterministic, tab-state, stdlib, no I/O, no execution, no new shared
helper, emits params only. Queue rank: **first in the net queue** — every answer
rests on source trust, and today a vendor press release can count as neutral
corroboration and the caveat is re-derived by eye each turn (VISION.md lens #3).
It does not overlap `source_rank` (metadata score), `prompt_injection_scan`
(adversarial text), `generality_audit`/`temporal_audit`/`provenance_check`
(other audit axes), `source_dedup`/`source_diversity` (identity/balance) or
`grounding_check` (quote fidelity). Proposed by ideate 2026-11-18.
