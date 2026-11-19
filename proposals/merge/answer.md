# MERGE SPEC: `answer` chain (C)

Status: IMPLEMENTED — survivor `apps/answer/` built (stage param, one shared
registry, review-only release gate), sim smoke passed per §5, bloat gate PASS
(`bloat_check.py answer answer_seed,answer_outline,answer_draft,answer_review`).
Merge-check #7444 PASS (2026-11-19): BLOAT/SMOKE/PATHS all PASS; README app
table + BATCH-QUEUE regenerated for the survivor.
Also supersedes the 4 folded app dirs (`apps/answer_{seed,outline,draft,review}`).
Scope: fold the 4-app delivery chain `answer_seed` → `answer_outline` →
`answer_draft` → `answer_review` into ONE survivor app `answer` with a `stage`
param.

## 1. Overlap table (with file refs)

| # | Overlap | Apps involved | File refs |
|---|---|---|---|
| 1 | **Param-paste chain instead of one registry.** `answer_seed` emits `seed_params`+`review_params`; `answer_outline` emits `draft_params`; `answer_review` emits `fix_params`. Each stage re-serializes the same numbered-sources + cited-claims registry to paste into the next stage — four registries, three paste hops, one logical draft. | all four | `apps/answer_seed/handler.py:292-295` (`seed_params`/`review_params` build), `:314-315` + `:328` (emit/echo) · `apps/answer_outline/handler.py:39` (`_DRAFT_CHARS` cap), `:288` (`draft_params` emit) · `apps/answer_review/handler.py:283` (`def _fix_params`) |
| 2 | **Claim/citation validation repeated.** `answer_seed` drops refuted/uncited rows; `answer_draft` flags `unsupported`; `answer_review` re-flags uncited/dangling citations + refuted-as-fact. Three passes over the same claim→source binding with slightly different rules. | `answer_seed` vs `answer_draft` vs `answer_review` | `apps/answer_seed/manifest.py` (`include=supported`, `dropped`/`unresolved` outputs) · `apps/answer_draft/manifest.py` (`unsupported` output) · `apps/answer_review/manifest.py` (`dangling_citations`, `uncovered_goals`, `ready` outputs) |
| 3 | **Coverage scoring ×2.** `answer_outline` computes `coverage_pct` + gaps over sections; `answer_review` checks `uncovered_goals` + goal coverage. Same "is every part answered" question asked at structure time and at gate time. | `answer_outline` vs `answer_review` | `apps/answer_outline/handler.py:102` (`assigned_count`/`coverage_pct`/`gaps`), `:288` · `apps/answer_review/manifest.py` (`uncovered_goals`, `summary` outputs) |
| 4 | **Stage state fragmented across four tabs.** Seed registry, outline sections, draft text and review verdicts live in four app tabs; the agent re-reads all four every turn to answer "where is my answer". One tab, four views. | all four | each handler's `_update_tabs` echo under its own `_tab_label` (e.g. `apps/answer_seed/handler.py:517`, `apps/answer_outline/handler.py:299`) |

## 2. Survivor design: `answer` (ONE app, `stage` param)

Control primitive (why this survivor is not just an offline template): it owns
the **delivery gate** — the `review` stage's `ready` flag is the single signal
that releases an answer. Seed/outline/draft stages cannot emit a releasable
answer; only `stage=review` with `ready=true` does. That is a genuine control
primitive (blocks premature delivery), not a template.

Enriched manifest sketch:

```python
MANIFEST = {
    "app_id": "answer",
    "name": "Answer",
    "description": (
        "Single staged delivery chain for a cited answer: seed cited claims, "
        "structure sections, compose the draft, gate delivery. Only the review "
        "stage can release. Offline, stdlib, no I/O."
    ),
    "parameters": [
        {"name": "stage", "type": "string", "required": True,
         "enum": ["seed", "outline", "draft", "review"],
         "description": "Which delivery stage to run (one per call; stages share one registry)."},
        {"name": "title", "type": "string", "required": False, "default": ""},
        {"name": "verdicts_json", ...},   # seed: claim_verdict rows in
        {"name": "sections_json", ...},   # outline: section defs in
        {"name": "claims_json", ...},     # outline/draft: claim assignment + binding
        {"name": "sources_json", ...},   # draft: numbered sources in
        {"name": "goals_json", ...},      # review: coverage goals in
        {"name": "allow_uncertain", "type": "boolean", "required": False, "default": False},
        {"name": "max_claims", "type": "integer", "required": False, "default": 12},
        {"name": "max_sources", "type": "integer", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "required": False, "default": 600},
    ],
    "outputs": [
        {"name": "success", ...}, {"name": "stage", ...},
        {"name": "ready", ...},           # THE control output: only review sets releasable true
        {"name": "draft", ...},           # composed text (draft/review stages)
        {"name": "outline", ...},         # structured sections (outline stage)
        {"name": "issues", ...},          # review-stage capped issue rows
        {"name": "fix", ...},             # ready-to-apply fix sketch (replaces fix_params paste)
        {"name": "unsupported", ...}, {"name": "uncovered", ...},
        {"name": "truncated", ...}, {"name": "error", ...},
    ],
}
```

Every stage and the user-visible capability it adds:

| Stage | Folded from | User-visible capability added |
|---|---|---|
| `seed` | `answer_seed` | Cited-claim registry: verdict rows → numbered sources + included/dropped with reasons |
| `outline` | `answer_outline` | Section structure: claim assignment + coverage gaps before prose exists |
| `draft` | `answer_draft` | Composed answer with inline [n] citations + unsupported-claim flag |
| `review` | `answer_review` | Delivery gate: ready flag + capped issues + fix sketch; the only releaser |

Shared internals (one copy): one numbered-sources + cited-claims registry (kills
rows 1/4), one claim→source binding validator (kills row 2: seed drops,
draft flags, review gates — same rule table, three severities), one coverage
scorer (kills row 3: outline reports it, review enforces it).

## 3. Deletion list (after survivor lands + sim smoke passes)

Delete these 4 app dirs entirely:

- `apps/answer_seed/`
- `apps/answer_outline/`
- `apps/answer_draft/`
- `apps/answer_review/`

## 4. Queued proposals to mark SUPERSEDED

None. All four chain apps are built; no gate-accepted-but-unbuilt proposal
targets the delivery chain. (The existing `proposals/answer_{seed,outline,draft,review}/`
SPECs are historical build records, not queue entries — leave them untouched.)

## 5. Simulator checks (for implementation time, per agent.md binding)

Run via `tests/sim_observe.py` semantics — observe, don't assert; one smoke per
stage (4 smokes, max 2 stages per run per COORDINATION.md rule 1):

1. Manifest parses, registry picks up `answer`, no core edits.
2. End-to-end chain on one registry, observed tab by tab: `seed` (verdict rows in → included/dropped with reasons) → `outline` (sections + assignment → coverage gaps) → `draft` (composed text + inline [n] + unsupported flag) → `review` (`ready` + issues + fix sketch). Observe the same claim ids and source numbers across all four stages — no re-paste drift (the row-1 fix).
3. Observe the gate property: `review` on a draft with a refuted-as-fact claim → `ready=false` + issue row; after applying the fix → `ready=true`. Observe that no other stage can emit `ready=true`.
4. Observe caps path (`max_claims=1`, tiny `max_chars`) → `truncated=True`, no exception; empty registry `draft`/`review` → clean `success=False` (or `ready=false` with reason), state unchanged.
5. Sim/runner parity: same action dict through simulator `_dispatch` and `AgentRunner` funnels through `AppTabManager.process_tab_operations`; own-tab state echo readable in `generate_interface` (≤50 lines).
