# Proposal: `generality_audit` (net)

Status: accepted by gate (2026-11-18) — built by dept/net and merged to main by gate (2026-11-18, net-check #6537 PASS); live in `apps/generality_audit/`, checked off in `BATCH-QUEUE.md` and listed in README. See `proposals/README.md`.

## Purpose (the weakness)
The research loop can verify a quote (`grounding_check`), locate the passage
(`evidence_passage`), adjudicate a claim (`claim_verdict`), check freshness
(`temporal_audit`), cluster agreement (`claim_cluster`) and audit the delivered
draft (`answer_review`) — but it cannot answer **"does the claim's scope match
the evidence's scope?"** Agents overgeneralize:

1. **A narrow study becomes a universal law.** `claim_extract` mines a claim like
   "all users prefer X" from a passage that actually says "42 of 50 surveyed
   users preferred X". `grounding_check` confirms the quote exists,
   `claim_verdict` accepts an evidence stance, `claim_cluster` finds agreement,
   and `answer_review` checks the `[n]` resolves — so the universal wording ships
   as settled fact when only a sample supports it.
2. **Nothing compares quantifiers to populations.** `evidence_passage` returns
   the exact sentence but has no notion of "this is a sample / single cohort /
   one year"; `temporal_audit` checks *time* cues only, not population cues.
3. **The agent re-derives the caveat every turn.** With no scope scoreboard it
   re-reads each passage and improvises "maybe I should add 'in this study'" —
   re-doing the same judgement on every context rebuild (VISION.md lens #3).

`generality_audit` is a deterministic, offline **claim-scope integrity gate** for
the research loop: register capped evidence rows `{id, text, population?}`
(passages from `evidence_passage`/`grounding_check`) and claim rows
`{id, text, evidence:[ids]}` (from `claim_extract`/`answer_draft`), then `audit`
each claim by matching a fixed table of quantifier cues (`all|every|always|never|
none|most|typically|usually|some|can|may|...`) against a fixed table of evidence
scope cues (`n=<d>`, participants/subjects/surveyed, "in this study", "among",
"one case", locality/year limits). It emits capped
`{id, claim, quantifier, scope_cues, verdict, reason, rewrite}` rows — verdict in
`scoped|overgeneralized|unknown` — with counts, a `dirty` flag, capped
`rewrite` suggestions (universal → hedged, or append the population), and a
ready-to-paste `answer_draft` fix sketch. Stdlib `json`/`re`, tab-state, no I/O,
fully human-observable in the simulator.

Distinct from `grounding_check` (quote exists, not scope), `evidence_passage`
(locate a passage, not compare scope), `claim_verdict` (stance, not quantifier),
`temporal_audit` (time cues, not population cues), `claim_cluster` (agreement,
not generality) and `answer_review` (citations/coverage, not quantifier strength).
No new shared helper.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "generality_audit",
    "name": "Generality Audit",
    "description": (
        "Deterministic offline claim-scope integrity gate for the research loop: "
        "register evidence passages and claims, detect universal quantifiers in "
        "claims that rest on sample/locality-scoped evidence, classify "
        "scoped/overgeneralized/unknown, emit capped rows with rewrite hints, "
        "counts, a dirty flag and a ready-to-paste answer_draft fix sketch. "
        "No fetch, no rewriting of stored sources, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "⚖️",
    "parameters": [
        {"name": "op", "type": "string", "description": "audit|set_evidence|set_claims|clear (default audit).", "required": False, "default": "audit", "enum": ["audit", "set_evidence", "set_claims", "clear"]},
        {"name": "evidence", "type": "list", "description": "For set_evidence or inline audit: [{id, text, population?}] passages from evidence_passage/grounding_check. A JSON string is also accepted.", "required": False},
        {"name": "claims", "type": "list", "description": "For set_claims or inline audit: [{id?, text, evidence:[id]}] from claim_extract/answer_draft. A JSON string is also accepted.", "required": False},
        {"name": "scope_mode", "type": "string", "description": "strict flags any universal cue with any evidence scope cue; balanced (default) also needs a sample/locality cue; loose flags only explicit sample-size cues.", "required": False, "default": "balanced", "enum": ["strict", "balanced", "loose"]},
        {"name": "max_claims", "type": "integer", "description": "Max claims consumed (1-40).", "required": False, "default": 20},
        {"name": "max_evidence", "type": "integer", "description": "Max evidence rows consumed (1-80).", "required": False, "default": 40},
        {"name": "max_rows", "type": "integer", "description": "Max row outputs (1-40).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per text/cue/rewrite/sketch char cap (1-500).", "required": False, "default": 240},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when evidence+claims parsed and an audit ran (a dirty result is a valid finding).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "dirty", "type": "boolean", "description": "True when any audited claim is overgeneralized.", "required": True},
        {"name": "claim_count", "type": "integer", "description": "Claims audited.", "required": False},
        {"name": "evidence_count", "type": "integer", "description": "Evidence rows in scope.", "required": False},
        {"name": "cued_count", "type": "integer", "description": "Claims carrying at least one recognized quantifier.", "required": False},
        {"name": "scoped_count", "type": "integer", "description": "Claims whose quantifier is consistent with their evidence.", "required": False},
        {"name": "overgeneralized_count", "type": "integer", "description": "Universal claims that lean on scoped evidence.", "required": False},
        {"name": "unknown_count", "type": "integer", "description": "Claims with no quantifier or no scope signal either way.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{id, claim, quantifier, scope_cues, verdict, reason, rewrite}] rows.", "required": False},
        {"name": "rewrite_params", "type": "string", "description": "Capped ready-to-paste answer_draft params carrying the rewritten claim texts when dirty, else empty.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when claims/evidence/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on malformed JSON, empty lists, invalid op/scope_mode or bad evidence ids.", "required": False},
    ],
    "config_schema": [
        {"name": "scope_mode", "type": "string", "label": "Scope Mode", "description": "strict|balanced|loose overgeneralization sensitivity.", "required": False, "default": "balanced"},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Maximum row outputs (1-40).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per text/cue/rewrite char cap (1-500).", "required": False, "default": 240},
    ],
}
```

## Handler plan (`handler.py`)
- Class `GeneralityAuditHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  No cross-app imports, no core edits, no I/O, no network, no writes.
- **Input:** decode `claims` / `evidence` from JSON strings or native lists; cap
  each. `op=set_evidence`/`set_claims` require a non-empty list of dicts with a
  non-empty `text` (and `id` for evidence); `audit` uses inline values when given
  else the stored ones; `clear` resets. Invalid op/scope_mode or malformed JSON
  is a clean `success=False` error; empty claims at audit is a clean error.
- **State:** strictly tab-authoritative — claims/evidence are passed as capped
  `claim_state` / `evidence_state` params and echoed into this app's own tab via
  `_update_tabs` under the same `_tab_label` (the `temporal_audit`/`claim_cluster`
  pattern). No module-global ledger (no new #115 instance); harness keys trusted
  (#107); caps via `ctx.get_app_config` with in-action fallback.
- **Cue tables (fixed, deterministic):** universal
  `all|every|each|always|never|none|no |any|100%|without exception`; near-universal
  `most|majority|typically|generally|usually|often|in general|nearly all`; hedged
  `some|many|several|can|may|might|in some cases|a number of`. Evidence scope
  cues: sample size (`n\s*=\s*\d+`, `participants|subjects|respondents|surveyed|
  sample of|cohort`), locality/context (`in this study|in our experiment|among|
  limited to|in a single|one case|observational|retrospective|in 19xx|in 20xx`)
  and an explicit `population` field. All matching is case-insensitive on the
  cleaned text, bounded by `max_chars`.
- **Verdict rules:** first quantifier found wins (universal > near-universal >
  hedged). `unknown` when the claim has no quantifier (reason "no quantifier to
  check") or when universal + no scope signal either way. `overgeneralized` when
  a universal claim cites evidence carrying a sample/locality cue (per
  `scope_mode`: strict = any scope cue, balanced = sample or locality cue, loose
  = explicit sample size only). Otherwise `scoped` (hedged claims, or universal
  claims whose evidence is explicitly universal / states a matching population).
  Unresolvable evidence ids count as `unknown`, not an error.
- **Rewrite:** for `overgeneralized`, cap and emit a concrete rewrite — replace
  the universal cue with a hedged one (`all→many`, `always→often`, `never→rarely`)
  or append "in <population>" from the evidence's `population`/first scope cue;
  `reason` names the cue and the cited evidence id. `dirty = overgeneralized_count
  > 0`; `rewrite_params` is a ready-to-paste `answer_draft` sketch carrying all
  rewritten claim texts when dirty (capped, else empty). All strings/capped lists
  bounded; `truncated` set when any cap bites. A dirty audit is `success=True`.
- **generate_interface:** `interface.build_interface` — header
  `[generality_audit] (label)`, `Claims: <n>  Overgeneralized: <n>  Dirty: <bool>`,
  capped `✓|✗|? <id> <quantifier> — <reason>` rows and a capped `Next: <rewrite>`
  line via `output.truncate_lines` (~50 lines). Empty hint:
  `{"claims":[{"id":"c1","text":"All users prefer X","evidence":["e1"]}],"evidence":[{"id":"e1","text":"42 of 50 surveyed users preferred X"}]}`.
- **get_action_summary:** `generality_audit: dirty=<bool> overgeneralized=N claims=N`.
- **Safety:** deterministic, read-only, stdlib only; no files/shell/network I/O,
  no writes, no source rewrites, no secrets; bounded evidence/claims/rows/chars;
  never mutates another tab. No new shared helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `generality_audit`.
2. `{"open_app":"generality_audit","params":{}}` → READ header + "Not executed yet" hint.
3. `set_evidence` with `{"id":"e1","text":"42 of 50 surveyed users preferred X"}` and
   `set_claims` with `{"id":"c1","text":"All users always prefer X","evidence":["e1"]}`
   → READ evidence/claim counts and the stored rows.
4. `audit` → READ `Overgeneralized: 1`, `Dirty: yes`, one `✗` row with
   `quantifier=all/always`, `scope_cues` showing `n=`/`surveyed`, a reason naming
   `e1`, a `rewrite` like "many users often prefer X (in this survey)", and a
   ready-to-paste `rewrite_params`.
5. Paste `rewrite_params` into `answer_draft` → READ the revised, hedged claim.
6. Change c1 to "Some users can prefer X" → re-audit → READ `scoped`, `Dirty: no`,
   a `✓` row and an empty `rewrite_params` (hedged claim needs no fix).
7. Evidence "across all tested regions, every site reported X" with c1 "All sites
   report X" → READ `scoped` (explicit universal evidence), not dirty.
8. A claim with no quantifier ("X is preferred") → READ `unknown`, not dirty,
   reason "no quantifier to check"; a universal claim citing a missing evidence id
   → READ `unknown`, not an error.
9. `{"scope_mode":"loose"}` on the survey sample → READ it no longer flags the
   locality-only cue; `{"scope_mode":"strict"}` → READ stricter flagging.
10. `{"claims":"not json"}`, `{"op":"nope"}`, empty claims, `{"scope_mode":"x"}`
    → READ clean `success=False` errors; `{"max_rows":1,"max_chars":5}` → READ
    `truncated=true`; `{"op":"clear"}` → READ header reset.
11. `{"list_tabs":true}` → confirm a single audit tab; `{"close_tab":"<id>"}` →
    close loop.

## Owning dept: **net**
Rationale: it is the missing *scope-integrity* capstone of the research loop,
beside `evidence_passage` (locate) → `grounding_check` (verify quote) →
`claim_verdict` (weigh stance) → `answer_review` (delivery gate): none of them
compares a claim's quantifier to the population its evidence actually covers, so
sample-sized findings are routinely delivered as universal facts. Offline stdlib,
tab-state, no I/O, no new shared helper. Queue rank: **first in the net queue** —
net is fully built/idle (last build `prompt_injection_scan`); the whole research
pipeline treats evidence as boolean/prose and no app guards generality, so this
cheap gate closes a real delivery risk without depending on any pending app.
Distinct from all existing net apps — none audits quantifier-vs-population scope.
