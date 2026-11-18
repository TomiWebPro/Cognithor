# Proposal: `contradiction_map` (net)

Status: accepted by gate (2026-11-18) — queued in `queues/net.md`; not built yet. Queue rank: first in `queues/net.md` (the two prior pending entries, `source_appraisal` and `citation_builder`, were built while this proposal was written). See `proposals/README.md`.

## Purpose (the weakness)

The research loop can find, dedupe, rank, appraise and verify sources, but it is
**blind to mutually exclusive claims stated in different words**. An agent can
collect "revenue grew 20%" from one source and "revenue fell 10%" from another,
ship both in one answer, and never notice the contradiction:

1. **`evidence_matrix.conflicts` only sees the *same* claim.** It flags a claim
   that has both a supporting and a contradicting evidence row (manual `stance`
   tagging). Two differently-worded claims about the same subject/attribute never
   enter the same matrix cell, so no conflict fires.
2. **`claim_cluster` groups near-duplicates, not opposites.** It clusters claims
   by token overlap; an opposite-polarity claim is a *different* claim and lands
   in a different cluster, where `claim_verdict` scores it in isolation.
3. **`claim_verdict` judges one claim against its own evidence**; it never
   compares two claims to each other. `source_compare` compares source envelopes,
   not claim-content compatibility.
4. **The check is re-derived by eye every turn.** Because nothing records the
   pairwise compatibility of the claim set, the agent re-reads all claims and
   re-decides "do these agree?" on every context rebuild (VISION.md lens #3),
   and under token pressure it just skips the question — producing a
   self-contradictory answer that a human in the simulator cannot inspect.

`contradiction_map` is a deterministic, offline **mutual-exclusivity detector**
over a capped set of source-tagged claims. Each claim is parsed into a fixed,
inspectable shape `{subject, attribute, polarity, quantity?, unit?, qualifiers}`
via documented cue tables and word-boundary regex; claims sharing a
normalized `subject+attribute` are grouped, and pairs within a group are flagged
when they cannot both be true by one of three fixed rules — opposite exclusive
categorical values, incompatible same-unit quantities, or opposite polarity with
no quantity and no hedge. Hedged claims (`may`, `approximately`, `reportedly`,
…) are never flagged as hard conflicts; they (and claims too incomplete to
parse) go to an `unresolved` list with a fixed reason. It emits capped conflict
pairs with snippets and sources, a `conflict_count`, a `clean` flag, and
ready-to-paste `claim_verdict` / `answer_draft` / `web_search` /
`evidence_matrix` handoffs. `op=add_claim` caches bounded claims; `map` detects;
`list`/`clear` manage the registry. Stdlib `json`/`re`/`collections`, tab-state,
no network/file/shell I/O — it only reasons over claims the agent already
extracted and emits params.

Distinct from `evidence_matrix` (same-claim stance conflict only, no cross-claim
pairwise check), `claim_cluster` (near-duplicate grouping, not contradiction),
`claim_verdict` (one claim's evidence), `source_compare` (source-level, not
claim-level), `source_appraisal` (credibility tier, not claim compatibility),
`claim_drift` (same claim across time), `counterevidence_plan` (generates
disconfirmation *queries*, not pairwise conflict verdicts) and `grounding_check`
(quote fidelity). No new shared helper.

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "contradiction_map",
    "name": "Contradiction Map",
    "description": (
        "Deterministic offline mutual-exclusivity detector for the research "
        "loop: parse capped source-tagged claims into a fixed subject/attribute/"
        "polarity/quantity shape, group by subject+attribute, flag pairs that "
        "cannot both be true (exclusive categorical, incompatible quantity, "
        "opposite polarity) with snippets and ready-to-paste claim_verdict / "
        "answer_draft / web_search / evidence_matrix handoffs. Stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "⚔️",
    "parameters": [
        {"name": "op", "type": "string", "description": "add_claim|list|map|clear (default map). map detects over claims_json or the cached registry.", "required": False, "default": "map", "enum": ["add_claim", "list", "map", "clear"]},
        {"name": "claims_json", "type": "string", "description": "JSON list of {claim,source?,doc_id?,confidence?} claim rows (claim_extract/evidence_matrix shape). A JSON string is also accepted.", "required": False, "default": "[]"},
        {"name": "claim", "type": "string", "description": "Claim text for add_claim, or a single inline claim for map when claims_json is empty.", "required": False, "default": ""},
        {"name": "source", "type": "string", "description": "Optional source label for the claim (source_notebook/doc_id), stored with the cached claim.", "required": False, "default": ""},
        {"name": "doc_id", "type": "string", "description": "Optional document id for add_claim/clear.", "required": False, "default": ""},
        {"name": "confidence", "type": "integer", "description": "Optional 0-3 confidence carried through to conflict rows and the verdict hint.", "required": False, "default": 2},
        {"name": "numeric_tolerance", "type": "number", "description": "Max |a-b| (same unit) treated as agreement, 0-100 (default 0).", "required": False, "default": 0},
        {"name": "max_claims", "type": "integer", "description": "Max cached/parsed claims (1-40, default 20).", "required": False, "default": 20},
        {"name": "max_pairs", "type": "integer", "description": "Max emitted conflict pairs (1-40, default 12).", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "description": "Per snippet/reason/hint char cap (1-500, default 200).", "required": False, "default": 200},
        {"name": "state_json", "type": "string", "description": "Capped JSON seed/transplant of the claim registry; wins over tab state when supplied.", "required": False},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op ran (a detected conflict is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "claim_count", "type": "integer", "description": "Claims parsed for this map.", "required": False},
        {"name": "group_count", "type": "integer", "description": "subject+attribute groups with >=2 claims.", "required": False},
        {"name": "conflict_count", "type": "integer", "description": "Mutually-exclusive pairs detected.", "required": False},
        {"name": "clean", "type": "boolean", "description": "True when no conflicts were detected on parseable claims.", "required": False},
        {"name": "conflicts", "type": "list", "description": "Capped [{a,b,kind,reason,snippet_a,snippet_b,sources}] rows.", "required": False},
        {"name": "groups", "type": "list", "description": "Capped [{subject,attribute,members}] rows for inspectability.", "required": False},
        {"name": "unresolved", "type": "list", "description": "Capped [{claim,reason}] rows: hedged or too-incomplete-to-compare claims (never guessed conflicts).", "required": False},
        {"name": "verdict_hint", "type": "string", "description": "Ready-to-paste claim_verdict params: mark both claims contested / lower confidence.", "required": False},
        {"name": "answer_hint", "type": "string", "description": "Ready-to-paste answer_draft hedge guidance: attribute or prefer the higher-credibility source.", "required": False},
        {"name": "search_hint", "type": "string", "description": "Ready-to-paste web_search / query_reformer params to find tie-breaking evidence.", "required": False},
        {"name": "matrix_hint", "type": "string", "description": "Ready-to-paste evidence_matrix add_evidence/set_stance rows for the conflicting claims.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when claims/pairs/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, empty claim, bad cap/tolerance or unknown op.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the map (runner-injected).", "required": False},
        {"name": "state_json", "type": "string", "description": "Full capped JSON claim registry; pass back via state_json for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "numeric_tolerance", "type": "number", "label": "Numeric Tolerance", "description": "Max same-unit difference treated as agreement (0-100).", "required": False, "default": 0},
        {"name": "max_claims", "type": "integer", "label": "Max Claims", "description": "Maximum cached/parsed claims (1-40).", "required": False, "default": 20},
        {"name": "max_pairs", "type": "integer", "label": "Max Pairs", "description": "Maximum conflict pairs emitted (1-40).", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per snippet/reason/hint char cap (1-500).", "required": False, "default": 200},
    ],
}
```

## Handler plan (`handler.py`)

- Class `ContradictionMapHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`/`collections`. No cross-app imports, no core edits, no
  network/file/shell I/O — it only reasons over supplied/cached claim text and
  emits params.
- **State:** the claim registry lives in this app's own tab via `_update_tabs`
  (tab-authoritative — no module global, no #115 instance); `state_json` is an
  explicit seed/transplant for self-tab read-back (the `evidence_matrix` /
  `source_appraisal` pattern). `add_claim` caches a bounded claim with source,
  `list` inspects, `map` reads `claims_json` or the registry, `clear` (optionally
  by `doc_id`) resets. Harness keys trusted; caps/tolerance via
  `ctx.get_app_config` (`_app_config_from`) with in-action fallback.
- **Deterministic parse (fixed, documented, case-insensitive word-boundary
  regex):** lowercase + whitespace/punctuation normalize, cap claim length.
  `attribute` from a fixed table over cue nouns/phrases (`revenue|growth|rate|
  price|count|status|existence|support|approval|risk|temperature|...`, each with
  a canonical key); `subject` = the normalized token run preceding the matched
  attribute cue (capped, else `""`); `polarity` from fixed cue tables — positive
  (`increased|grew|rose|up|improved|above|true|yes|approved|exists`) vs negative
  (`decreased|fell|dropped|down|worsened|below|false|no|rejected|absent|not`);
  `quantity` = first signed number with optional `%`/unit after the cue;
  `unit` = matched `%`/currency/unit token or `""`; `qualifiers` = hedge cues
  (`may|might|could|approximately|about|roughly|estimated|reportedly|some|
  possibly`). All matches deduped and char-capped.
- **Grouping:** claims with identical non-empty normalized `subject` and
  `attribute` form a group (cap group size/rows). A claim missing subject or
  attribute never enters a group for conflict detection — it is recorded in
  `unresolved` with reason `incomplete_parse`, never guessed.
- **Conflict rules (fixed precedence, one reason per pair, deduped):**
  1. `categorical` — both claims unhedged, same subject+attribute, opposite
     polarity and no quantities from a fixed exclusive-value vocabulary
     (increase/decrease, true/false, exists/absent, approved/rejected) →
     "opposite exclusive categorical values".
  2. `numeric` — both claims carry a quantity with the same non-empty unit and
     `abs(a-b) > numeric_tolerance` → "incompatible same-unit quantities"
     (includes opposite-signed percentages).
  3. `polarity` — both unhedged, opposite polarity, no quantities → "opposite
     polarity without qualification".
  Hedged claims (any qualifier) are sent to `unresolved` with reason `hedged`
  and never flagged as hard conflicts. Pairs are capped by `max_pairs`; `clean`
  = `conflict_count == 0` over parseable claims (an all-`unresolved` map is
  `clean=true` with a warning row, never a fabricated conflict).
- **Handoffs:** `verdict_hint` = `claim_verdict` evidence rows marking both
  claims contested with confidence capped by the lower input confidence;
  `answer_hint` = `answer_draft` attribute/hedge guidance naming the two sources;
  `search_hint` = `web_search`/`query_reformer` params requesting tie-breaking
  evidence on the shared subject+attribute; `matrix_hint` = `evidence_matrix`
  `add_evidence` rows for the same under one question. All are requests/guidance,
  never a fabricated fact or truth verdict.
- **generate_interface:** `interface.build_interface` — header
  `[contradiction_map] (label)`, line
  `Claims: <c>  Groups: <g>  Conflicts: <n>  Unresolved: <u>  Clean: <bool>`,
  capped `<a> <> <b>  (<kind>)  <reason>` rows and capped `Unresolved:` /
  `Next:` lines via `output.truncate_lines` (~50 lines). Empty hint:
  `execute with {"claims_json":[{claim,source?},...]}`.
- **get_action_summary:**
  `contradiction_map: <op> -> claims=<c> conflicts=<n> clean=<bool>`.
- **Safety:** deterministic, tab-state only, read-only on other tabs, no
  network/file/shell I/O, no execution, no secrets; bounded claims/pairs/rows/
  chars; never mutates or runs another app, never asserts which claim is true.
  No new shared helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)

1. `python main.py -s` → select agent → install/enable `contradiction_map`,
   `claim_extract`, `evidence_matrix`, `claim_verdict`, `answer_draft`,
   `web_search`, `query_reformer`.
2. `{"open_app":"contradiction_map","params":{}}` → READ header + "provide
   claims_json" hint.
3. `map` with `claims_json` = two claims on the same subject/attribute with
   opposite polarity and no hedge ("revenue grew 20%" / "revenue fell 10%"),
   each with a `source` → READ `conflict_count=1`, `clean=false`, one conflict
   row `kind=polarity` or `kind=numeric` with both snippets/sources.
4. READ `verdict_hint`; paste into `claim_verdict` → READ accepted with both
   claims contested. READ `matrix_hint`; paste into `evidence_matrix` → READ
   accepted with one supports + one contradicts row under one question.
5. READ `answer_hint`; paste into `answer_draft` → READ accepted hedge guidance.
   READ `search_hint`; paste into `web_search` / `query_reformer` → READ accepted
   tie-breaking query params.
6. Keep the two claims but add a hedge ("may have grown 20%") → READ the hedged
   claim moved to `unresolved` with reason `hedged` and `conflict_count=0`,
   `clean=true`.
7. Use two same-unit quantities with `|a-b|` below `numeric_tolerance` → READ no
   numeric conflict; raise the difference above tolerance → READ a `numeric`
   conflict row. Use an incomplete claim (no attribute cue) → READ an
   `unresolved` row with reason `incomplete_parse`, never a conflict.
8. Edge/error: malformed `claims_json`, empty claim, bad `max_claims`/
   `max_pairs`/`max_chars`/`numeric_tolerance`, unknown op → each READ a clean
   `success=False`; long claim list + `max_claims=2`, `max_pairs=1`,
   `max_chars=6` → READ `truncated=true`.
9. `add_claim` two claims, `list` → READ them re-read from the tab; `map` on the
   registry → READ the same conflict as the inline path (offline parity);
   `clear` → READ empty; `{"list_tabs":true}` → confirm a single
   contradiction_map tab; `{"close_tab":"<id>"}` → close it.

## Owning dept: **net**

Rationale: it is the missing *cross-claim consistency* layer of the research
loop, beside `evidence_matrix`, `claim_cluster` and `claim_verdict` — offline,
deterministic, tab-state, stdlib, no I/O, no execution, no new shared helper,
emits params only. Queue rank: **first in the net queue** — the two prior pending
entries (`source_appraisal` credibility and `citation_builder` attribution) were
built while this proposal was written; both improve source trust, while this
detects that the *claims themselves* disagree, a failure mode neither can see. It does not overlap
`evidence_matrix` (same-claim stance conflict), `claim_cluster` (near-duplicate
grouping), `claim_verdict` (single-claim evidence), `source_compare` /
`source_appraisal` (source-level), `claim_drift` (temporal) or
`counterevidence_plan` (query generation). Proposed by ideate 2026-11-18.
