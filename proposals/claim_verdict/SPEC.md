# Proposal: `claim_verdict` (net)

Status: accepted by gate (2026-11-17) — built by dept/net and merged to main by gate (2026-11-17); live in `apps/claim_verdict/`. See `proposals/README.md`.

## Purpose (the weakness)
The research loop now has a step for every *mechanical* move: `query_planner`
plans searches, `web_search`/`fetch_url` fetch, `html_to_text` cleans,
`claim_extract` mines candidate claims, `source_rank` prioritises sources,
`source_notebook` records evidence, `evidence_matrix` maps questions vs evidence
and flags conflicts/gaps, and `answer_draft` composes the cited answer. What it
still lacks is the actual **decision**: deciding *what to believe* about a single
claim. `evidence_matrix` surfaces that a claim has both supporting and
contradicting evidence, but does not resolve it into a verdict. Concretely,
agents:

1. **Flip-flop verdicts across turns** — "is X true?" is re-decided by eyeballing
   the latest tab each turn, so the same claim is called supported one turn and
   uncertain the next as context is rebuilt.
2. **Weight one loud source over several consistent ones** — there is no
   confidence math; a single high-confidence contradiction or a single confident
   support dominates simply because it was read last.
3. **Cannot express "insufficient evidence" cleanly** — with only one source,
   the claim is either asserted as fact or dropped, so `answer_draft` receives an
   unsupported claim dressed as a settled one.

`claim_verdict` is a per-agent, tab-state **verdict calculator**: given a named
claim and a list of evidence items (`{text, source, stance, confidence}` where
`stance` is `supports`/`contradicts`/`neutral`), compute an aggregate verdict
(`supported`/`refuted`/`uncertain`), a confidence score and a short rationale
citing the strongest support and contradiction. It enforces a `min_evidence`
threshold (too few directional items → `uncertain`) and a margin rule (support
weight vs contradiction weight). It emits a capped, ready-to-paste
`{claim, verdict, confidence, rationale, citations}` row for `answer_draft`.
Distinct from `evidence_matrix` (multi-question map, conflicts/gaps) and
`answer_draft` (composition). Tab-state only, stdlib, no I/O, no new helper.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "claim_verdict",
    "name": "Claim Verdict",
    "description": (
        "Per-agent tab-state verdict calculator: aggregate a claim's evidence "
        "(supports/contradicts/neutral + confidence) into supported/refuted/"
        "uncertain with a confidence score, rationale and ready-to-paste "
        "citations for answer_draft. No filesystem/network I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "⚖️",
    "parameters": [
        {"name": "op", "type": "string", "description": "set|evaluate|list|get|clear (default evaluate).", "required": False, "default": "evaluate", "enum": ["set", "evaluate", "list", "get", "clear"]},
        {"name": "name", "type": "string", "description": "Verdict/claim name for set/evaluate/get/clear.", "required": False},
        {"name": "claim", "type": "string", "description": "Claim text (op=set).", "required": False},
        {"name": "evidence", "type": "list", "description": "For set: [{text, source, stance, confidence}] with stance supports|contradicts|neutral and confidence 0..1.", "required": False},
        {"name": "min_evidence", "type": "integer", "description": "Min directional (support/contradict) items before a firm verdict (1-10).", "required": False, "default": 2},
        {"name": "support_threshold", "type": "float", "description": "Absolute weighted margin needed for supported/refuted (0..1).", "required": False, "default": 0.15},
        {"name": "max_evidence", "type": "integer", "description": "Max evidence items retained (max 30).", "required": False, "default": 10},
        {"name": "max_chars", "type": "integer", "description": "Per text/source char cap (max 1000).", "required": False, "default": 300},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op was applied.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "name", "type": "string", "description": "Verdict name.", "required": False},
        {"name": "verdict", "type": "string", "description": "supported | refuted | uncertain (op=evaluate).", "required": False},
        {"name": "confidence", "type": "float", "description": "Average directional evidence confidence 0..1.", "required": False},
        {"name": "rationale", "type": "string", "description": "Capped one-line rationale with counts, top support/contradict and weighted margin.", "required": False},
        {"name": "citations", "type": "list", "description": "Capped [{source, stance, confidence}] of the strongest support and contradiction.", "required": False},
        {"name": "evidence_count", "type": "integer", "description": "Number of evidence items evaluated.", "required": False},
        {"name": "ready", "type": "boolean", "description": "True when verdict != uncertain (safe to hand to answer_draft).", "required": False},
        {"name": "verdicts", "type": "list", "description": "Capped [{name, claim, verdict, confidence}] rows (op=list).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when evidence/text were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on invalid op, unknown name, bad stance/confidence or missing evidence.", "required": False},
    ],
    "config_schema": [
        {"name": "max_evidence", "type": "integer", "label": "Max Evidence", "description": "Maximum evidence items retained (1-30).", "required": False, "default": 10},
        {"name": "min_evidence", "type": "integer", "label": "Min Evidence", "description": "Min directional items for a firm verdict (1-10).", "required": False, "default": 2},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per text/source char cap (max 1000).", "required": False, "default": 300},
    ],
}
```

## Handler plan (`handler.py`)
- Class `ClaimVerdictHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  No cross-app imports, no core edits, no I/O.
- **State:** named verdicts are stored in `params` as
  `{name: {claim, evidence, min_evidence, support_threshold}}`; after each
  mutating op the handler returns `_update_tabs` rewriting this app's own tab
  params under the same `_tab_label` (the `task_board`/`evidence_matrix` pattern),
  so verdicts survive the per-turn context rebuild. Per-agent, per-tab — no
  shared mutable state.
- **set:** validate `name`, `claim`, `evidence` (a list of dicts; `stance` in the
  fixed enum, `confidence` clamped to [0,1], default 0.5 for neutral); cap
  `max_evidence` and truncate each `text`/`source` via `output.truncate_text`.
  Unknown stance or non-numeric confidence → clean error (never silently
  treated as neutral).
- **evaluate:** require an existing named verdict with at least one directional
  item, else clean `success=False` error. Let `sup = Σ confidence` over
  `supports`, `con = Σ confidence` over `contradicts`, `n = sup+con` count of
  directional items.
  - If `n < min_evidence` → `verdict="uncertain", ready=false, reason=insufficient_evidence`.
  - Else `margin = (sup_con_weight - con_weight) / (sup+con)`;
    `margin >= support_threshold` → `supported`;
    `margin <= -support_threshold` → `refuted`; otherwise `uncertain`.
  - `confidence = round((sup+con)/n, 3)` (average directional confidence, 0..1).
  - `rationale` = capped `N support(s), M contradict(s); top support "<text>"
    [source]; top contradict "<text>" [source]; margin=<±0.xx>`.
  - `citations` = strongest (highest-confidence) support and contradiction rows;
    `ready = verdict != "uncertain"`. Empty/neutral-only evidence → uncertain.
- **list / get / clear:** inspect or remove named verdicts; unknown name → clean
  error.
- **generate_interface:** `interface.build_interface` — header
  `[claim_verdict] (label)`, `Verdict: <name>  <verdict>  confidence=<x.xx>`,
  the capped `rationale`, capped `citations` rows and capped verdict rows via
  `output.truncate_lines` (~25 lines). Empty hint: `execute with {"op": "set",
  "name": "x", "claim": "...", "evidence": [...]}`.
- **get_action_summary:** `claim_verdict: <name> -> <verdict> conf=<x.xx>`.
- **Safety:** deterministic, tab-state only; no file/shell/network I/O, no
  secrets; bounded evidence/verdicts/values. No new shared helper (reuses
  `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `claim_verdict`.
2. `{"open_app": "claim_verdict", "params": {}}` → READ header + "Not executed
   yet" hint.
3. `{"command": "execute", "app_id": "claim_verdict", "action": {"op": "set", "name": "release", "claim": "v2 is faster", "evidence": [{"text": "benchmark A: 20% faster", "source": "nasa.gov", "stance": "supports", "confidence": 0.9}, {"text": "benchmark B: 18% faster", "source": "edu", "stance": "supports", "confidence": 0.8}]}}`
   → READ the stored claim and evidence count.
4. `{"op": "evaluate", "name": "release"}` → READ `verdict=supported`,
   `ready=true`, `confidence≈0.85`, a rationale citing both supports, a
   `citations` row and a ready-to-paste row for `answer_draft`.
5. Re-`set` the same claim with an added high-confidence
   `{"stance": "contradicts", "confidence": 0.85}` item → evaluate → READ
   `verdict=uncertain` (or `refuted` if the contradiction dominates), the
   `margin` in the rationale, and both support/contradict citations.
6. Single-evidence case (`min_evidence=2`, one support) → READ
   `verdict=uncertain`, `ready=false`, reason `insufficient_evidence`.
7. `{"op": "list"}` → READ a capped verdicts row; `{"op": "get", "name":
   "nope"}` → READ clean error; `{"op": "clear"}` → READ empty.
8. `set` with an invalid `stance` or `confidence` → READ clean `success=false`;
   `max_evidence=1` on a long list → READ `truncated=true`; evaluate with no
   stored verdict → READ clean error.
9. `{"list_tabs": true}` → confirm `_update_tabs` kept a single verdict tab;
   `{"close_tab": "<id>"}` → close loop.

## Owning dept: **net**
Rationale: it is the belief/decision layer of net's research loop, beside
`evidence_matrix` (maps conflicts/gaps), `source_rank` (orders sources) and
`answer_draft` (composes the answer); it is stdlib-only, tab-state, and needs no
new shared helper. Queue rank: **first in the net queue** — net is fully
built/idle, and the "what should we believe about this claim?" decision is the
last thing still reconstructed ad hoc each turn, so a deterministic verdict with
a confidence and rationale is the missing piece that stops `answer_draft` from
presenting contested or under-evidenced claims as settled fact.
