# Proposal: `temporal_audit` (net)

Status: accepted by gate (2026-11-18) — built and merged to main (2026-11-18, gate: temporal_audit/🕰️). See `proposals/README.md`.

## Purpose (the weakness)
The research loop now checks almost every dimension of an answer *except time*.
`query_planner` plans, `source_rank`/`relevance_score` rank, `fetch_url`/
`html_to_text` collect, `claim_extract`/`evidence_matrix` map, `claim_verdict`
adjudicates, `metric_reconcile` reconciles dated *numbers*, `answer_draft`
composes and `answer_review` gates delivery. But prose claims that depend on
*when* something was true pass the whole pipeline unchecked:

1. **Temporal language is trusted at fetch time and then forgotten.** A claim
   like "the current release is 2.4" or "as of 2024, the service was free" is
   adjudicated by `claim_verdict` against whatever the source said when it was
   fetched. Nothing re-checks that "current"/"latest"/"still" is still true
   relative to the question's as-of date, so a 2019 article can support a
   "current" claim in a 2026 answer and read as fully supported.
2. **Source dates are discarded at claim extraction.** `source_notebook`
   records publication/retrieval dates and `source_rank` even scores freshness,
   but once a claim is extracted the date of the source behind it is no longer
   inspected for prose (only `metric_reconcile` looks at dates, and only for
   numeric observations).
3. **There is no refresh signal.** When an agent realizes a temporal claim may
   be stale it has no ready-to-paste query to re-verify it — it rewrites the
   whole research plan from scratch, re-spending fetch budget.

`temporal_audit` is a read-only, deterministic **temporal-validity gate** for the
research loop: cache bounded sources (`{id, published?, retrieved?}`) and claims
(`{text, sources:[id]}`), detect a fixed set of temporal cue phrases, compare
each cited source's date to an explicit `question_as_of` and `max_age_days`,
classify each cued claim as `fresh | stale | undated | conflicting` (or
`no_cue`), emit capped rows and counts plus a `dirty` flag, and a ready-to-paste
`query_planner.add_query` refresh sketch. It does **not** fetch, rewrite the
answer, or judge truth — only whether a time-sensitive claim is supported by
time-appropriate evidence. Stdlib `json`/`re`/`datetime`, tab-state, fully
human-observable in the simulator.

Distinct from `metric_reconcile` (dated *numeric* observations), `answer_review`
(draft integrity: citations/coverage/verdict conflicts, no dates), `source_rank`
(source freshness at ranking time) and `source_compare` (pairwise source prose,
no as-of math).

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "temporal_audit",
    "name": "Temporal Audit",
    "description": (
        "Read-only temporal-validity gate for research claims: detect fixed "
        "temporal cue phrases in prose claims, compare each cited source date "
        "to an explicit as-of date and max_age_days, classify cued claims as "
        "fresh/stale/undated/conflicting, and emit capped rows, counts, a dirty "
        "flag and a ready-to-paste query_planner refresh sketch. No fetch, no "
        "rewrite, no truth judgement, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🕰️",
    "parameters": [
        {"name": "op", "type": "string", "description": "audit|set_sources|set_claims|clear (default audit).", "required": False, "default": "audit", "enum": ["audit", "set_sources", "set_claims", "clear"]},
        {"name": "sources", "type": "list", "description": "For set_sources or inline audit: [{id, published?, retrieved?, url?}] in source_notebook shape. A JSON string is also accepted.", "required": False},
        {"name": "claims", "type": "list", "description": "For set_claims or inline audit: [{text, sources:[id], as_of?}] from claim_extract/answer_draft. A JSON string is also accepted.", "required": False},
        {"name": "question_as_of", "type": "string", "description": "Reference date YYYY|YYYY-MM|YYYY-MM-DD for the question. Empty = derive from the latest source date; no source dates = compare claims to each other only.", "required": False, "default": ""},
        {"name": "max_age_days", "type": "integer", "description": "A cued claim whose cited sources are all older than this is stale (1-3650).", "required": False, "default": 365},
        {"name": "max_claims", "type": "integer", "description": "Max claims consumed (1-50).", "required": False, "default": 20},
        {"name": "max_sources", "type": "integer", "description": "Max sources consumed (1-100).", "required": False, "default": 40},
        {"name": "max_rows", "type": "integer", "description": "Max row outputs (1-50).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per text/query/sketch char cap (1-1000).", "required": False, "default": 300},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when sources+claims parsed and an audit ran (a dirty result is valid).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "as_of", "type": "string", "description": "Normalized as-of date actually used, or empty when derived to none.", "required": False},
        {"name": "dirty", "type": "boolean", "description": "True when any cued claim is stale/undated/conflicting.", "required": True},
        {"name": "claim_count", "type": "integer", "description": "Claims audited.", "required": False},
        {"name": "cued_count", "type": "integer", "description": "Claims with at least one temporal cue.", "required": False},
        {"name": "fresh_count", "type": "integer", "description": "Cued claims fully within the freshness window.", "required": False},
        {"name": "stale_count", "type": "integer", "description": "Cued claims whose cited sources are all too old.", "required": False},
        {"name": "undated_count", "type": "integer", "description": "Cued claims with no dated cited source.", "required": False},
        {"name": "conflicting_count", "type": "integer", "description": "Cued claims with mutually inconsistent or future-dated sources.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{claim_index, text, cue, source_dates, verdict, reason}] rows.", "required": False},
        {"name": "refresh_params", "type": "string", "description": "Capped ready-to-paste query_planner add_query sketch for stale/undated claims, else empty.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when sources/claims/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty/malformed lists, invalid date or invalid op.", "required": False},
    ],
    "config_schema": [
        {"name": "max_age_days", "type": "integer", "label": "Max Age Days", "description": "Freshness window for cued claims (1-3650).", "required": False, "default": 365},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Maximum row outputs (1-50).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per text/query char cap (1-1000).", "required": False, "default": 300},
    ],
}
```

## Handler plan (`handler.py`)
- Class `TemporalAuditHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  No cross-app imports, no core edits, no I/O, no network.
- **State:** canonical `sources` / `claims` held per `agent_id`
  (the `claim_verdict`/`source_compare` module-dict pattern); an explicit param
  always wins so a human can seed/transplant state. Echo the current state and
  last audit summary into this app's own tab via `_update_tabs` under the same
  `_tab_label` so it survives the per-turn context rebuild. Harness keys
  (`agent_id`, `_app_config`, `_tab_label`) are trusted/injected (#107); read
  caps via `ctx.get_app_config` with an in-action fallback. `op=clear` resets.
- **Input:** accept `sources`/`claims` as lists or JSON strings; cap at
  `max_sources`/`max_claims`/`max_chars`; clean `success=False` errors on
  malformed JSON, non-list input, non-dict entries, a claim with empty `text`,
  or a claim with no `sources`. `set_*` ops only store; `audit` computes.
- **Date parse (deterministic):** accept `YYYY`, `YYYY-MM`, `YYYY-MM-DD`;
  normalize missing month/day to `01`; reject impossible values with a clean
  error. `question_as_of` defaults to the latest `retrieved`/`published` date
  across sources; if no source carries a date, `as_of=""` and the audit falls
  back to comparing cited dates between claims (conflict detection only) — no
  real wall clock is ever read.
- **Cue detection:** regex over lowercased claim text for a fixed bounded set:
  `current(ly)?`, `latest`, `newest`, `as of <year>`, `today`, `now`,
  `recent(ly)?`, `still`, `up to date`. At most 3 cues retained per claim
  (capped). A claim with no cue is classified `no_cue` (informational, never
  makes the audit dirty).
- **Verdict per cued claim** over the dates of its cited sources (deduped,
  capped):
  - none of the cited sources has a date → `undated`, dirty;
  - `as_of` present and every cited date is older than
    `as_of - max_age_days` → `stale`, dirty;
  - any cited date is later than `as_of` + a small slack (default 31 days) →
    `conflicting` (cannot be valid at the question's as-of), dirty;
  - cited dates span more than 2 years → `conflicting` (sources disagree about
    recency), dirty;
  - otherwise → `fresh`.
  Each row carries the matched `cue`, the sorted `source_dates` and a short
  inspectable `reason`. Counts and `dirty` derive from the rows.
- **Refresh sketch:** for `stale`/`undated` claims, build a capped JSON
  `{"op":"add_query","query":"<claim keywords> <as_of year> latest status"}` sketch
  (keywords = up to 8 non-stopword tokens from the claim text) in
  `refresh_params`; empty when clean. Shown as a ready-to-paste `Next:` hint.
- **generate_interface:** `interface.build_interface` — header
  `[temporal_audit] (label)`, `As of: <date|->  Claims: N  Cued: C  Fresh: F  Stale: S  Undated: U  Conflict: X  Dirty: <bool>`,
  capped `[<i>] <verdict> cue=<cue> dates=<...> — <reason>` rows and a capped
  `Next: <refresh_params>` line via `output.truncate_lines` (~50 lines).
  Empty hint: `execute with {"op":"set_sources","sources":[{"id":"s1","published":"2019-05-01"}]}`.
- **get_action_summary:** `temporal_audit: dirty=<bool> cued=C stale=S undated=U conflict=X`.
- **Safety:** deterministic, read-only, stdlib only; no fetch, no writes, no
  shell, no secrets, no truth/verdict rewriting; bounded sources/claims/rows/
  chars; never mutates another tab. No new shared helper (reuses `interface`/
  `output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `temporal_audit`.
2. `{"open_app": "temporal_audit", "params": {}}` → READ header + "Not executed
   yet" hint.
3. `{"op":"set_sources","sources":[{"id":"s1","published":"2019-05-01"}]}`,
   `{"op":"set_claims","claims":[{"text":"The current release is 2.4","sources":["s1"]}]}`,
   `{"op":"audit","question_as_of":"2026-01-01","max_age_days":365}` → READ
   `Cued: 1`, `Stale: 1`, `Dirty: yes`, a `stale` row with `cue=current`, and a
   populated `refresh_params` sketch.
4. Add `{"id":"s2","published":"2025-11-01"}` and point the claim at `s2` →
   re-audit → READ `Fresh: 1`, `Stale: 0`, `Dirty: no`, empty `refresh_params`.
5. Point a cued claim at an undated source → READ an `undated` row and
   `Undated: 1`.
6. Set `question_as_of="2020-01-01"` with a source published `2025-01-01` →
   READ a `conflicting` row and `Conflict: 1`.
7. Claim with no temporal cue ("The API has two endpoints") → READ a `no_cue`
   row that does not raise `dirty`.
8. Omit `question_as_of` while sources carry dates → READ `as_of` derived from
   the latest source date; omit all source dates → READ `as_of: -` and only
   inter-claim conflict rows.
9. `{"sources":"not json"}`, `{"claims":{"text":"x"}}`, a claim with no
   `sources`, and `{"question_as_of":"nonsense"}` → READ clean `success=False`
   errors; `{"max_rows":1}` on a multi-claim audit → READ `truncated=True` and
   one row.
10. `{"op":"clear"}` → READ header reset; `{"list_tabs":true}` → confirm a
    single audit tab; `{"close_tab":"<id>"}` → close loop.

## Owning dept: **net**
Rationale: it is the missing temporal gate of the research loop, beside
`claim_verdict` (per-claim truth), `answer_review` (delivery integrity) and
`metric_reconcile` (dated numbers). Stdlib-only, offline (URLs never fetched),
tab-state, no new shared helper. Queue rank: **first in the net queue** — net is
fully built/idle (last build `answer_seed`), and every existing research gate
treats evidence as boolean, prose, a set or a number, so a "current" claim
backed by a years-old source still reaches the user as fully supported. Low
cost, isolated, high leverage; it makes the VISION human-observable rule apply
to *when* a fact was true, not just *what* it said.
