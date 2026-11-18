# Proposal: `answer_seed` (net)

Status: accepted by gate (2026-11-18) — built by dept/net and merged to main by gate (2026-11-18); live in `apps/answer_seed/`. See `proposals/README.md`.

## Purpose (the weakness)
The research loop has strong mining and verification tools but a **lossy last
mile into the answer**:

1. **`claim_verdict` stops at a citation sketch.** It evaluates a claim's
   evidence into `supported|refuted|uncertain` plus a capped `citations` list of
   `{source, stance, confidence}` — but it does not produce the rows
   `answer_draft` actually consumes. The agent must hand-map each `source`
   string to a numbered source id (S1, S2, ...) and re-list the supported claims
   on every turn, because context is rebuilt from `generate_interface()`
   (VISION.md lens #3, waste).
2. **The mapping is silently wrong.** Two verdicts citing the same URL under
   different spellings become two sources; a `refuted` or `uncertain` claim can
   be pasted into the draft as fact; a citation with no resolvable source is
   dropped without a signal. `answer_review` only catches these *after* the
   draft exists, when repair costs a full extra loop.
3. **No ready-to-paste seed.** Even after the mapping is done mentally, the
   `answer_draft` init params and the `answer_review` review params are retyped
   from scratch.

`answer_seed` is a deterministic, read-only **verdict→draft seed adapter** for
the research loop: from a capped list of `claim_verdict`-shaped rows, assign
stable source ids by canonicalized source key, dedupe, keep only eligible claims
(default: `supported`), and emit `answer_draft` init params, `answer_review`
review params, a `dropped` list with reasons, a coverage signal and a `ready`
gate. Stdlib `json`/`re`/`urllib.parse`, tab-state, no I/O, fully human-observable
in the simulator. Distinct from `claim_verdict` (evaluates evidence, emits only a
citations sketch), `answer_draft` (renders a draft from hand-built rows),
`answer_review` (delivery gate on an existing draft) and `evidence_matrix`
(question↔evidence tracker). No new shared helper.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "answer_seed",
    "name": "Answer Seed",
    "description": (
        "Deterministic read-only verdict-to-answer_draft seed adapter for the "
        "research loop: map claim_verdict rows into numbered sources and cited "
        "claims, drop refuted/uncertain/uncited rows with reasons, and emit "
        "ready-to-paste answer_draft and answer_review params. Stdlib, "
        "tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🔗",
    "parameters": [
        {"name": "op", "type": "string", "description": "build|add|list|clear (default build). build regenerates the seed from the verdict registry.", "required": False, "default": "build", "enum": ["build", "add", "list", "clear"]},
        {"name": "title", "type": "string", "description": "Answer title/question passed into the answer_draft seed.", "required": False, "default": ""},
        {"name": "verdicts_json", "type": "string", "description": "JSON list of claim_verdict-shaped rows {name, claim|text, verdict, ready?, citations:[{source, url?, title?, stance?}]} for build/add.", "required": False, "default": "[]"},
        {"name": "verdicts_state", "type": "string", "description": "Capped JSON seed/transplant of the verdict registry; wins over tab state when supplied.", "required": False},
        {"name": "include", "type": "string", "description": "supported|non_uncertain|all — which verdicts may enter the seed (default supported).", "required": False, "default": "supported", "enum": ["supported", "non_uncertain", "all"]},
        {"name": "dedupe", "type": "boolean", "description": "Collapse citation refs with the same canonical source key into one numbered source (default true).", "required": False, "default": True},
        {"name": "max_claims", "type": "integer", "description": "Max cited claims in the seed (1-50, default 20).", "required": False, "default": 20},
        {"name": "max_sources", "type": "integer", "description": "Max numbered sources in the seed (1-50, default 20).", "required": False, "default": 20},
        {"name": "max_citations", "type": "integer", "description": "Max citation refs kept per claim (1-10, default 4).", "required": False, "default": 4},
        {"name": "max_chars", "type": "integer", "description": "Per text/source/title char cap (1-1000, default 300).", "required": False, "default": 300},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a seed was built or a registry op applied (an empty seed is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "title", "type": "string", "description": "Answer title as resolved.", "required": False},
        {"name": "sources", "type": "list", "description": "Capped [{id, url, title}] rows with stable S<n> ids.", "required": False},
        {"name": "claims", "type": "list", "description": "Capped [{text, source_ids:[S<n>,...]}] rows for included claims.", "required": False},
        {"name": "seed_params", "type": "dict", "description": "Ready-to-paste answer_draft params {op:'init', title, sources, claims}.", "required": False},
        {"name": "review_params", "type": "dict", "description": "Ready-to-paste answer_review params {op:'review', draft:[{text,citations:[int]}], sources:[url]} for the same seed.", "required": False},
        {"name": "included_count", "type": "integer", "description": "Claims that entered the seed.", "required": False},
        {"name": "dropped", "type": "list", "description": "Capped [{name, reason}] rows; reason in refuted|uncertain|no_citation|unknown_verdict.", "required": False},
        {"name": "unresolved", "type": "list", "description": "Capped citation refs that could not yield a source key (char-capped).", "required": False},
        {"name": "source_count", "type": "integer", "description": "Numbered sources emitted.", "required": False},
        {"name": "coverage", "type": "string", "description": "Compact cited/total signal, e.g. 'cited=3 total=3'.", "required": False},
        {"name": "ready", "type": "boolean", "description": "True when every included claim has >=1 resolved citation and no uncertain/refuted claim was forced in by include=all.", "required": False},
        {"name": "verdicts", "type": "list", "description": "Capped [{name, verdict, citations}] rows for op=list.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when claims/sources/citations/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, non-list input, unknown op/include or a bad cap.", "required": False},
    ],
    "config_schema": [
        {"name": "include", "type": "string", "label": "Include", "description": "supported|non_uncertain|all (default supported).", "required": False, "default": "supported"},
        {"name": "dedupe", "type": "boolean", "label": "Dedupe Sources", "description": "Collapse identical canonical source keys (default true).", "required": False, "default": True},
        {"name": "max_claims", "type": "integer", "label": "Max Claims", "description": "Maximum cited claims (1-50).", "required": False, "default": 20},
        {"name": "max_sources", "type": "integer", "label": "Max Sources", "description": "Maximum numbered sources (1-50).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per text/source char cap (1-1000).", "required": False, "default": 300},
    ],
}
```

## Handler plan (`handler.py`)
- Class `AnswerSeedHandler(AppHandler)`; imports only
   `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
   No cross-app imports, no core edits, no file/shell/network I/O, no writes to
   other tabs — it only consumes verdict rows and emits param sketches.
- **State:** the verdict registry is echoed into this app's own tab via
   `_update_tabs` (tab-authoritative — no new #115 global). `verdicts_state`
   wins for seed/transplant; `op=clear` resets, `op=add` appends capped rows.
   Harness keys trusted/injected (#107); caps via `ctx.get_app_config` with an
   in-action fallback.
- **Input:** `verdicts_json` must parse to a JSON list of objects; any other
   shape, an unknown `op`/`include` value or a bad cap is a clean `success=False`
   error. A row needs a non-empty `claim` or `text` and a `verdict` in
   `supported|refuted|uncertain`; `ready` (bool) from `claim_verdict` is honored
   as advisory. All text is char-capped before use; no regex from input is
   compiled (no ReDoS surface).
- **Source ids:** canonical key = lowercased URL with scheme/`www.`/fragment/
   common tracking params stripped when `url` is present, else lowercased
   trimmed `title`/`source`. Assign stable `S1..Sn` in first-seen order; with
   `dedupe=true` equal keys share an id (the first row's url/title wins).
   Empty keys go to `unresolved` instead of becoming a source.
- **Filter:** drop rows whose verdict is not allowed by `include` (`refuted` or
   `uncertain` → that reason), rows with no citation after resolution
   (`no_citation`), and rows with an unrecognized verdict (`unknown_verdict`).
   Each dropped row is recorded with its reason. Cap claims, sources and
   citations; set `truncated` when any cap binds.
- **Hand-off:** `seed_params = {"op":"init","title":<title>,"sources":<sources>,
   "claims":<claims>}` for `answer_draft`; `review_params =
   {"op":"review","draft":[{"text":..,"citations":[<S-numbers>]},...],
   "sources":[<urls>]}` for `answer_review`. Neither app is imported. `ready`
   is false when any forced-in claim is refuted/uncertain or any included claim
   has zero resolved citations.
- **generate_interface:** `interface.build_interface` — header
   `[answer_seed] (label)`, `Title: <title>  Claims: <included>  Sources: <n>
   Dropped: <d>  Ready: <yes/no>`, capped `S<n> <url|title>` and
   `<claim> -> S1,S2` rows, a `Dropped: <name> (<reason>)` note and a
   `Next: <seed_params>` hint via `output.truncate_lines` (~50 lines). Empty
   hint: `execute with {"verdicts_json":"[{\"claim\":\"...\",\"verdict\":\"supported\",\"citations\":[{\"source\":\"https://example.org/a\"}]}]"}`.
- **get_action_summary:**
   `answer_seed: claims=<included> sources=<n> dropped=<d> ready=<yes/no>`.
- **Safety:** deterministic, read-only, stdlib only (`json`/`re`/
   `urllib.parse`); no I/O, no writes, no execution, no network, no secrets
   (all text char-capped and echoed only into capped rows/sketches). Never
   mutates a tab other than its own. No new shared helper (reuses
   `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `answer_seed`.
2. `{"open_app":"answer_seed","params":{}}` → READ header + "Not executed yet"
   hint.
3. `{"title":"Are tidal turbines scalable?","verdicts_json":"[{\"name\":\"v1\",\"claim\":\"Tidal turbines reach 10 MW.\",\"verdict\":\"supported\",\"citations\":[{\"source\":\"https://example.org/a\",\"title\":\"Ocean Report\"},{\"source\":\"https://example.org/b\"}]},{\"name\":\"v2\",\"claim\":\"Costs fell 40%.\",\"verdict\":\"supported\",\"citations\":[{\"source\":\"https://www.example.org/a?utm=x#top\",\"title\":\"Ocean Report\"}]},{\"name\":\"v3\",\"claim\":\"Wildlife impact is nil.\",\"verdict\":\"refuted\",\"citations\":[{\"source\":\"https://example.org/c\"}]}]"}` →
   READ two `sources` rows (the `www`/tracking/fragment variant deduped to the
   same S1), two `claims` rows with `source_ids`, `included_count=2`, a
   `dropped` row for `v3` with reason `refuted`, `ready=true`, `seed_params` and
   `review_params`.
4. Paste `seed_params` into `answer_draft` (`init`) and add a claim → READ the
   draft with inline `[1]` citations; paste `review_params` into
   `answer_review` → READ `ready=true` with no dangling-citation issue
   (hand-off checks).
5. `{"include":"all"}` on the same registry → READ the refuted claim included,
   `ready=false`, and an `answer_review`-shaped sketch that would flag it.
6. A verdict with `"citations":[]` and one with `"source":""` → READ a
   `no_citation` drop and an `unresolved` row respectively.
7. `{"dedupe":false}` on step 3 → READ two distinct source ids for the two URL
   spellings (dedupe disabled).
8. `{"verdicts_json":"not json"}`, `{"include":"bogus"}`,
   `{"verdicts_json":"{\"a\":1}"}` → READ clean `success=False` errors with the
   registry unchanged.
9. `{"max_claims":1}` / `{"max_sources":1}` / `{"max_citations":1}` /
   `{"max_chars":20}` on the wider input → READ `truncated=true` and capped
   rows; `{"op":"clear"}` → header reset.
10. `{"op":"list"}` → READ the capped verdict registry; `{"op":"add",
    "verdicts_json":"[...]"}` → READ the appended row.
11. `{"list_tabs":true}` → confirm `_update_tabs` kept a single seed tab;
    `{"close_tab":"<id>"}` → close loop.

## Owning dept: **net**
Rationale: it is the missing last-mile adapter of the research loop, beside
`claim_verdict` (evaluates evidence) and `answer_draft` (renders a cited answer)
— deterministic stdlib, tab-state, no I/O, no new shared helper. Queue rank:
**first in the net queue** — net is fully built/idle (last build `claim_cluster`,
run 52) and every existing research app mines, ranks or verifies evidence, but
nothing turns the finished verdicts into the rows `answer_draft` needs, so the
agent re-maps sources and re-lists claims by hand every turn and silently drops
refuted/duplicate citations before `answer_review` can catch them. This app
consumes what `claim_verdict` already emits and hands ready-to-paste params to
`answer_draft` and `answer_review`, so the two chain rather than overlap.
Distinct from `answer_review` (gate on a built draft) and `evidence_matrix`
(question↔evidence tracker). Proposed by ideate 2026-11-18; pending gate
acceptance / not built.
