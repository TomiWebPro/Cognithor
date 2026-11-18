# Proposal: `claim_drift` (net)

Status: accepted by gate (2026-11-18) — built by dept/net (commit 2bf8218) and merged to main by gate (2026-11-18); live in `apps/claim_drift/`, checked off in `BATCH-QUEUE.md` and listed in README. See `proposals/README.md`.

## Purpose (the weakness)
The research loop can score, cluster and verdict every claim, but it has no
memory of **how a verdict changed as evidence arrived**. `claim_verdict` is
stateless: it recomputes `supported`/`refuted`/`uncertain` from the evidence
list handed to it on this turn. `evidence_matrix` records questions + current
evidence and surfaces conflicts, and `metric_reconcile` picks the current value
of a *number* — none keeps the stance history of a claim across turns.

1. **A verdict flip is invisible.** A claim that was `uncertain` at turn 2 and
   became `supported` at turn 5 after a new source arrived is treated as if it
   had always been supported. Nothing surfaces *what flipped, when, and on what
   evidence*, so the agent cannot tell whether the new source actually changed
   the conclusion or whether an old verdict was simply overwritten.
2. **Confidence erosion is invisible too.** A verdict that stays `supported`
   while its confidence slides 85 → 40 as earlier evidence is disproved still
   reads as a solid `supported` row in `answer_seed`/`answer_draft`. The draft
   inherits a stale confidence with no signal to re-fetch or re-verify.
3. **The same analysis is re-derived every turn.** With context rebuilt each
   turn, comparing "what did I conclude last turn vs now" is done by eye from
   raw tabs and paid on EVERY turn (VISION.md lens #3). The dev loop just proved
   this pattern's value with `flaky_detector` (cross-run test stability); the
   research loop has no equivalent.

`claim_drift` is a deterministic, read-only, offline **cross-turn claim-verdict
stability tracker**: from a capped list of `claim_verdict`-shaped snapshots,
key each claim (explicit `id` or a normalized token signature), build its
stance/confidence history, classify it as `flipped` / `escalated` / `eroded` /
`stable` / `new` / `single`, flag `contested` claims and an overall
`trustworthy` signal, and emit ready-to-paste `query_planner` / `claim_verdict`
/ `answer_seed` next actions. Stdlib `json`/`re`, tab-state, no I/O, no
execution, fully human-observable. Distinct from `claim_verdict` (one snapshot,
no history), `claim_cluster` (groups near-duplicate claims, no time axis),
`metric_reconcile` (numeric values, not verdict stance), `evidence_matrix`
(current evidence snapshot, no verdict history) and `flaky_detector` (test
statuses, not research claims).

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "claim_drift",
    "name": "Claim Drift",
    "description": (
        "Read-only offline cross-turn claim-verdict stability tracker for the "
        "research loop: from capped claim_verdict-shaped snapshots classify each "
        "tracked claim as flipped/escalated/eroded/stable/new/single, flag "
        "contested claims and a trustworthy signal, and emit ready-to-paste "
        "query_planner / claim_verdict / answer_seed next actions. No I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "📉",
    "parameters": [
        {"name": "op", "type": "string", "description": "analyze|clear (default analyze).", "required": False, "default": "analyze", "enum": ["analyze", "clear"]},
        {"name": "snapshots", "type": "list", "description": "List (or JSON string) of claim_verdict-shaped snapshots in turn order: [{label?, verdicts?:[{id?,claim,stance:supported|refuted|uncertain,confidence?:0-100,evidence_count?:int,sources?:[str]}]}].", "required": False},
        {"name": "confidence_delta", "type": "integer", "description": "Confidence change needed to call escalated/eroded (5-50).", "required": False, "default": 15},
        {"name": "max_snapshots", "type": "integer", "description": "Max snapshots consumed (1-30).", "required": False, "default": 12},
        {"name": "max_claims", "type": "integer", "description": "Max distinct claims tracked (1-60).", "required": False, "default": 30},
        {"name": "max_rows", "type": "integer", "description": "Max history/rows emitted (1-60).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "description": "Per claim/label/reason char cap (1-500).", "required": False, "default": 240},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a snapshot list was parsed and a drift report emitted.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "snapshot_count", "type": "integer", "description": "Snapshots consumed.", "required": False},
        {"name": "claim_count", "type": "integer", "description": "Distinct claims tracked.", "required": False},
        {"name": "claims", "type": "list", "description": "Capped [{key,claim,status,first_stance,last_stance,confidence_delta,flips,history,reason}] rows.", "required": False},
        {"name": "counts", "type": "object", "description": "{flipped,escalated,eroded,stable,new,single}.", "required": False},
        {"name": "flipped", "type": "list", "description": "Capped claim keys that changed stance at least once.", "required": False},
        {"name": "contested", "type": "list", "description": "Capped claim keys whose first and last stance disagree or that flipped >=2 times.", "required": False},
        {"name": "trustworthy", "type": "boolean", "description": "True when no claim flipped/contested and the latest snapshot has no uncertain or low-confidence verdicts.", "required": True},
        {"name": "refresh_params", "type": "string", "description": "Capped ready-to-paste query_planner params to re-search flipped/contested claims.", "required": False},
        {"name": "review_params", "type": "string", "description": "Capped ready-to-paste claim_verdict params to recompute the top contested claim.", "required": False},
        {"name": "seed_params", "type": "string", "description": "Capped ready-to-paste answer_seed params from the latest snapshot's non-refuted verdicts.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when snapshots/claims/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty/malformed snapshots, bad op or bad caps.", "required": False},
    ],
    "config_schema": [
        {"name": "confidence_delta", "type": "integer", "label": "Confidence Delta", "description": "Change required to call escalated/eroded (5-50).", "required": False, "default": 15},
        {"name": "max_claims", "type": "integer", "label": "Max Claims", "description": "Max distinct claims tracked (1-60).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per claim/label/reason cap (1-500).", "required": False, "default": 240},
    ],
}
```

## Handler plan (`handler.py`)
- Class `ClaimDriftHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`. No cross-app imports, no core edits, no file/shell/network
  I/O, no test/verdict execution.
- **State:** last report echoed into this app's own tab via `_update_tabs`
  (tab-authoritative — no new `#115` global); `op=clear` resets. Harness keys
  trusted (#107); caps via `ctx.get_app_config` with in-action fallback.
- **Input:** decode `snapshots` from a JSON string or native list; cap to
  `max_snapshots` (keep the LATEST ones when over cap so the current state is
  never dropped); clamp `confidence_delta` and all caps. Each snapshot may carry
  `label` (default `s<n>`) and a `verdicts` list of
  `{id?, claim, stance, confidence?, evidence_count?, sources?}`. Char-cap
  every claim/label; valid stances are `supported`/`refuted`/`uncertain`
  (unknown stance → clean `success=False`). Empty/malformed snapshots, bad op or
  bad caps → clean `success=False`, state unchanged.
- **Keying:** use `id` when present, else a normalized signature: lowercase,
  `[a-z0-9]+` tokens, drop a small stopword set, sort, join the first 8 with
  `_`. This makes the same claim match across snapshots even without an id.
  Duplicate keys inside one snapshot: keep the latest occurrence and note a
  capped reason. Cap distinct keys at `max_claims`.
- **History:** per key, append `{label, stance, confidence}` in snapshot order
  (a claim absent from a snapshot is not recorded — no invented "no verdict").
  Compute `first_stance`, `last_stance`, `flips` = adjacent stance changes,
  and `confidence_delta = last - first` (missing confidence treated as unknown
  and excluded from the delta).
- **Classification (priority order):**
  - `flipped` — `flips >= 1`; record `flip_from`/`flip_to`/`flip_at` in `reason`.
  - `eroded` — stance unchanged and `confidence_delta <= -confidence_delta`.
  - `escalated` — stance unchanged and `confidence_delta >= +confidence_delta`.
  - `new` — first appearance is in the LATEST snapshot.
  - `stable` — appears in ≥2 snapshots, same stance, small confidence change.
  - `single` — seen exactly once and not new.
  Emit capped history rows `label:stance(conf)` and a capped reason.
- **Flags:** `contested` = first stance != last stance OR `flips >= 2`.
  `trustworthy` = no flipped/contested claim anywhere AND the latest snapshot
  contains no `uncertain` verdict and no confidence below `confidence_delta`
  (treat it as a low-confidence floor). `success=True` even when dirty.
- **Ready-to-paste next actions:**
  - `refresh_params` = `{"queries":[...]}` built from flipped/contested claim
    texts (a `query_planner.add` seed), empty with a hint when none.
  - `review_params` = `{"claim":<top contested text>,"evidence":[...]}`
    from the top contested row's latest `sources`, the exact shape
    `claim_verdict` accepts.
  - `seed_params` = `{"verdicts":[...latest-snapshot rows with stance != refuted...]}`
    (the exact shape `answer_seed` accepts), so a trustworthy snapshot chains
    straight into drafting.
- **generate_interface:** `interface.build_interface` — header
  `[claim_drift] (label)`, `Snapshots: <n>  Claims: <n>  Trustworthy: <bool>`,
  `flipped=<n> escalated=<n> eroded=<n> stable=<n>`, capped
  `claim — status (reason)` rows and a capped `Next:` line via
  `output.truncate_lines` (~50 lines). Empty hint:
  `execute with {"op":"analyze","snapshots":[{label,verdicts:[...]}, {...}]}`.
- **get_action_summary:** `claim_drift: <op> -> snapshots=<n> claims=<n> flipped=<n> trustworthy=<bool>`.
- **Safety:** deterministic, read-only, offline stdlib; no files/shell/network,
  no execution, no secrets; bounded snapshots/claims/rows/chars; never mutates
  another tab. No new shared helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `claim_drift`,
   `claim_verdict`, `answer_seed`, `query_planner`.
2. `{"open_app":"claim_drift","params":{}}` → READ header + "analyze" hint.
3. Three snapshots: s1 `A=uncertain(45)`, `B=supported(80)`; s2 `A=uncertain(55)`,
   `B=supported(82)`; s3 `A=supported(88, new source)`, `B=supported(40)` →
   READ `flipped=[A]`, `eroded=[B]`, `trustworthy=false`, A's reason naming
   `uncertain→supported at s3`, B's `confidence_delta=-40`.
4. READ `refresh_params` naming A, `review_params` carrying A's latest sources,
   and `seed_params` carrying only non-refuted latest verdicts.
5. Paste `review_params` into `claim_verdict` → READ a recomputed verdict;
   paste `seed_params` into `answer_seed` → READ the draft seed; paste
   `refresh_params` into `query_planner` → READ the queued queries.
6. A run where every claim keeps the same stance and confidence ≥ floor → READ
   `Trustworthy: yes`, empty flipped/contested, `stable` filled.
7. Keying path: same claim with no `id` but reworded token order → READ it
   tracked as one key, not two; an id present → READ exact-id keying.
8. Caps/edges: 15 snapshots with `max_snapshots=12` → READ the 12 LATEST kept
   and `truncated=true`; `confidence_delta=30` → READ B drop out of `eroded`;
   a claim first seen in the latest snapshot → READ `new`.
9. Error paths: empty `snapshots`, malformed JSON, invalid stance, `{"op":"nope"}`
   → each READ a clean `success=False`; `{"op":"clear"}` → READ empty.
10. `{"list_tabs":true}` → confirm a single drift tab; `{"close_tab":"<id>"}` → close it.

## Owning dept: **net**
Rationale: it is a pure analysis layer for the research loop, stdlib-only,
tab-state, no execution, no I/O, no new shared helper, and it consumes the
`claim_verdict` shape net already produces. Queue rank: **first in the net
queue** — net is fully built/idle (last build `question_intake`, run 71) and
every downstream tool faithfully amplifies a verdict that flipped silently;
this is the research-loop analogue of the just-proven `flaky_detector` pattern
(join results across turns) and it hands re-search/re-verdict/draft steps back
to existing apps. It does not overlap `claim_verdict` (one snapshot),
`claim_cluster` (grouping), `metric_reconcile` (numeric values),
`evidence_matrix` (current evidence) or `flaky_detector` (test statuses).
