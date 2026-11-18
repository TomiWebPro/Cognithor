# Proposal: `comparison_matrix` (net)

Status: accepted by gate (2026-11-18) — queued in `queues/net.md`; not built yet. Queue rank: third among the unbuilt net entries (behind `contradiction_map` and `source_load_map`). See `proposals/README.md`.

## Purpose (the weakness)

The research loop has a step for almost every mechanical move — intake, plan,
search, pool, fetch, rank, extract, weigh, draft, review — but it has **no
coverage view for comparison questions**. "Compare A and B on speed, cost and
ergonomics", "which of these three libraries is best on X/Y/Z", "how does the
2024 version differ from the 2026 one on these five axes" are among the most
common research asks, and agents still answer them by eye:

1. **Comparison answers are lopsided.** With no explicit options×dimensions
   grid, the agent writes two paragraphs about option A (the one it read first)
   and one line about option B, then re-derives balance on every context rebuild
   (VISION.md lens #3). `question_intake` splits a multi-part question but never
   checks that each part received equal treatment; `answer_outline` structures
   prose but has no matrix to structure *from*.
2. **Empty cells are invisible.** A dimension with no evidence for one option is
   silently omitted rather than flagged as a gap, so a comparison presented as
   complete is really 4 of 9 cells filled. `evidence_matrix` is a **claim×source**
   stance view and `evidence_sufficiency` scores **sub-question** coverage;
   neither keys on (option, dimension), so a hole in the grid passes every gate.
3. **Contested cells read as settled.** Two sources disagree on "A's cost"
   (`source_compare` flags the prose clash, `metric_reconcile` reconciles one
   numeric metric), but nothing carries the disagreement into the cell the answer
   is drawn from, so the draft states one figure as fact.
4. **A human in the simulator sees no grid.** The evidence lives in a dozen
   cards; there is no single human-inspectable table saying "B/cost = gap,
   A/ergonomics = contested" — the human-drivability rule fails exactly where
   balance matters most.

`comparison_matrix` is a deterministic, offline **tab-state options×dimensions
coverage builder**. Ops: `set` (name the question, capped `options` and
`dimensions` with optional weights), `add` (capped evidence rows
`{option, dimension, value?, source?, stance?, as_of?}` — straight from
`claim_extract`/`claim_verdict`/`metric_reconcile` shapes), `matrix` (build the
grid, classify each cell `supported|contested|unsupported|empty|out_of_scope`,
compute coverage counts and a `balanced` flag), `list`, `clear`. It emits a
compact tab-readable grid plus ready-to-paste handoffs: `web_search` /
`query_planner.add` for empty cells, `claim_verdict` / `metric_reconcile` /
`source_compare` for contested cells, `answer_outline` / `answer_draft` for a
balanced structure, and `answer_review` as the final delivery gate. Stdlib
`json`/`re`/`collections`, offline, tab-state, no filesystem/network/shell I/O,
no execution — evidence strings are data only, never fetched. No new shared
helper (reuses `apps/_lib/interface`, `apps/_lib/output`).

Distinct from `evidence_matrix` (claim×source stance matrix, no option/dimension
axes), `source_compare` (two sources' prose contradictions, no grid),
`metric_reconcile` (one metric's numeric conflict), `claim_verdict` (one claim),
`evidence_sufficiency` (sub-question coverage, not cell coverage),
`answer_outline` / `answer_draft` / `answer_review` (structure/review prose, no
grid), `question_intake` (splits parts, no evidence view) and `comparison`-adjacent
`source_rank`/`relevance_score` (rank, no coverage). Emits params only.

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "comparison_matrix",
    "name": "Comparison Matrix",
    "description": (
        "Deterministic offline options-by-dimensions coverage builder for the "
        "research loop: fill a comparison grid from capped evidence rows, flag "
        "empty / unsupported / contested cells, score coverage and balance, and "
        "emit ready-to-paste web_search / claim_verdict / metric_reconcile / "
        "answer_outline / answer_draft / answer_review handoffs. Stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "▦",
    "parameters": [
        {"name": "op", "type": "string", "description": "set|add|matrix|list|clear (default matrix).", "required": False, "default": "matrix", "enum": ["set", "add", "matrix", "list", "clear"]},
        {"name": "name", "type": "string", "description": "Named matrix (default 'default').", "required": False, "default": "default"},
        {"name": "question", "type": "string", "description": "Comparison question/scope (set), <=600 chars.", "required": False, "default": ""},
        {"name": "options", "type": "list", "description": "For set: capped option labels (<=12). A JSON string is also accepted.", "required": False},
        {"name": "dimensions", "type": "list", "description": "For set: capped dimension labels (<=12), or [{name,weight?}] rows.", "required": False},
        {"name": "rows", "type": "list", "description": "For add: [{option,dimension,value?,source?,stance?,as_of?}] evidence rows; JSON string accepted.", "required": False},
        {"name": "option", "type": "string", "description": "Single evidence option (add convenience).", "required": False, "default": ""},
        {"name": "dimension", "type": "string", "description": "Single evidence dimension (add convenience).", "required": False, "default": ""},
        {"name": "value", "type": "string", "description": "Cell value/claim text for the add convenience (<= max_chars).", "required": False, "default": ""},
        {"name": "source", "type": "string", "description": "Evidence source label/URL (data only, never fetched).", "required": False, "default": ""},
        {"name": "stance", "type": "string", "description": "supports|contradicts|neutral for the cell value (default supports).", "required": False, "default": "supports", "enum": ["supports", "contradicts", "neutral"]},
        {"name": "min_balance", "type": "number", "description": "Max allowed per-option coverage spread for balanced=true (0..1, default 0.25).", "required": False, "default": 0.25},
        {"name": "max_options", "type": "integer", "description": "Max options (1-12, default 6).", "required": False, "default": 6},
        {"name": "max_dimensions", "type": "integer", "description": "Max dimensions (1-12, default 6).", "required": False, "default": 6},
        {"name": "max_rows", "type": "integer", "description": "Max evidence rows retained (1-300, default 120).", "required": False, "default": 120},
        {"name": "max_chars", "type": "integer", "description": "Per value/source/snippet char cap (1-500, default 200).", "required": False, "default": 200},
        {"name": "agent_id", "type": "string", "description": "State owner (trusted harness id injected by the runner).", "required": False, "default": ""},
        {"name": "state_json", "type": "string", "description": "Capped JSON seed/transplant of the matrix registry; wins over tab state when supplied.", "required": False},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op ran (gaps/contested cells are a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "name", "type": "string", "description": "Matrix used/affected.", "required": False},
        {"name": "question", "type": "string", "description": "Comparison question in effect.", "required": False},
        {"name": "option_count", "type": "integer", "description": "Options in the grid.", "required": False},
        {"name": "dimension_count", "type": "integer", "description": "Dimensions in the grid.", "required": False},
        {"name": "cell_count", "type": "integer", "description": "options x dimensions cells.", "required": False},
        {"name": "filled_count", "type": "integer", "description": "Cells with at least one supported value.", "required": False},
        {"name": "coverage", "type": "number", "description": "filled_count / cell_count (0..1).", "required": False},
        {"name": "balanced", "type": "boolean", "description": "True when per-option coverage spread <= min_balance and no option is empty.", "required": False},
        {"name": "clean", "type": "boolean", "description": "True when every cell is supported and balanced.", "required": False},
        {"name": "cells", "type": "list", "description": "Capped [{option,dimension,status,value,source,count}] rows, one per populated cell.", "required": False},
        {"name": "empty_cells", "type": "list", "description": "Capped [{option,dimension,reason}] cells with no evidence.", "required": False},
        {"name": "contested_cells", "type": "list", "description": "Capped [{option,dimension,values,sources,reason}] cells with opposing stances.", "required": False},
        {"name": "gaps", "type": "list", "description": "Capped per-option gap counts and the weakest-covered option.", "required": False},
        {"name": "report", "type": "string", "description": "Compact tab-readable grid with per-cell status symbols.", "required": False},
        {"name": "search_hint", "type": "string", "description": "Ready-to-paste web_search / query_planner.add params for empty cells.", "required": False},
        {"name": "verdict_hint", "type": "string", "description": "Ready-to-paste claim_verdict / metric_reconcile / source_compare params for contested cells.", "required": False},
        {"name": "outline_hint", "type": "string", "description": "Ready-to-paste answer_outline params: one section per dimension, every option covered.", "required": False},
        {"name": "draft_hint", "type": "string", "description": "Ready-to-paste answer_draft params seeded from supported cells.", "required": False},
        {"name": "review_hint", "type": "string", "description": "Ready-to-paste answer_review params carrying cell statuses as the final gate.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when options/dimensions/rows/cells/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, unknown option/dimension in add, bad stance/caps, or unknown op.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent owning the matrix (runner-injected).", "required": False},
        {"name": "state_json", "type": "string", "description": "Full capped matrix registry; pass back via state_json for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "min_balance", "type": "string", "label": "Min Balance", "description": "Max per-option coverage spread 0..1 for balanced=true (e.g. 0.25).", "required": False, "default": "0.25"},
        {"name": "max_options", "type": "integer", "label": "Max Options", "description": "Maximum compared options (1-12).", "required": False, "default": 6},
        {"name": "max_dimensions", "type": "integer", "label": "Max Dimensions", "description": "Maximum comparison dimensions (1-12).", "required": False, "default": 6},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Maximum evidence rows retained (1-300).", "required": False, "default": 120},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per value/source/snippet char cap (1-500).", "required": False, "default": 200},
    ],
}
```

## Handler plan (`handler.py`)

- Class `ComparisonMatrixHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`/`collections`. No cross-app imports, no core edits, no
  filesystem/shell/network I/O, no execution — `source` strings are data only
  (never resolved or fetched). It only reasons over supplied evidence and emits
  params.
- **State:** named matrices + last grid live in this app's own tab via
  `_update_tabs` (tab-authoritative — no module global, no #115 instance; the
  `question_intake`/`evidence_sufficiency` pattern). `state_json` is an explicit
  seed/transplant for self-tab read-back; `list` re-reads via the injected
  context, `clear` resets. Harness keys trusted; caps/threshold via
  `ctx.get_app_config` (`_app_config_from`) with in-action fallback.
- **Decode (deterministic):** `options`/`dimensions`/`rows` accept a JSON string
  or an already-decoded list/dict. A dimension may be `{"name":..., "weight":...}`
  or a plain label (weight defaults to 1). Text is control-char-scrubbed and
  char-capped; rows with an option/dimension not in the declared axes are a clean
  `success=False` (never silently added, so the grid shape stays stable).
- **Ops:** `set` validates unique, capped option/dimension labels and seeds an
  empty grid; `add` appends capped evidence rows (dedup on the full normalized
  row, idempotent); `matrix` classifies each (option, dimension) cell — `empty`
  (no row), `supported` (only `supports`/`neutral` rows), `contested` (a
  `supports` and a `contradicts` row, or `>= 2` distinct values with opposing
  stances), `unsupported` (only `contradicts` rows) — and picks a representative
  value/source by a fixed order (most corroborating rows, then latest `as_of`,
  then input order); `list`/`clear` manage state. Unknown op / bad stance /
  malformed JSON → clean `success=False`.
- **Scoring (fixed):** `coverage = filled / (options*dimensions)` where `filled`
  counts `supported`+`contested` cells (a contested cell is *known*, not empty).
  Per-option coverage uses weighted dimensions; `balanced = spread <= min_balance`
  and no option has coverage 0. `clean = balanced and coverage == 1.0 and no
  contested cell`. `gaps` names the lowest-coverage option and each option's
  empty cells. Absence of evidence is never guessed as support.
- **Handoffs:** `search_hint` targets empty/unsupported cells via
  `web_search`/`query_planner.add`; `verdict_hint` sends contested cells to
  `claim_verdict` / `metric_reconcile` / `source_compare`; `outline_hint` emits
  one `answer_outline` section per dimension with every option named;
  `draft_hint` seeds `answer_draft` from supported cells; `review_hint` carries
  cell statuses into `answer_review`. All are ready-to-paste param payloads —
  never an executed search and never a rewritten answer.
- **generate_interface:** `interface.build_interface` — header
  `[comparison_matrix] (label)`, line
  `Options: <o>  Dimensions: <d>  Coverage: 0.xx  Balanced: <bool>  Contested: <c>`,
  a compact grid (one line per option, one `✓/⚠/✗/·` token per dimension), then
  capped `Empty:` / `Contested:` / `Next:` lines via `output.truncate_lines`
  (~50 lines). Empty hint: `execute with {"op":"set","question":"...",
  "options":["A","B"],"dimensions":["speed","cost"]}`.
- **get_action_summary:**
  `comparison_matrix: <op> -> cells=<n> coverage=0.xx balanced=<bool> contested=<c>`.
- **Safety:** deterministic, tab-state only, read-only on other tabs, stdlib,
  no network/file/shell I/O, no execution, no secrets; bounded options,
  dimensions, rows, cells and chars; never mutates or runs another app, never
  invents evidence for an empty cell. No new shared helper (reuses `interface`/
  `output`).

## Simulator test steps (observe, don't assert)

1. `python main.py -s` → select agent → install/enable `comparison_matrix`,
   `query_planner`, `web_search`, `claim_verdict`, `metric_reconcile`,
   `source_compare`, `answer_outline`, `answer_draft`, `answer_review`.
2. `{"open_app":"comparison_matrix","params":{}}` → READ header + "set options
   and dimensions" hint.
3. `set` question "compare A and B on speed and cost", `options=["A","B"]`,
   `dimensions=["speed","cost"]` → READ `Options: 2  Dimensions: 2  Coverage: 0.00`,
   a 2×2 all-`·` grid, and a non-empty `search_hint`.
4. `add` one supported row for A/speed, one for A/cost, one for B/speed →
   `matrix` → READ `Coverage: 0.75`, a `·` token at B/cost, an `empty_cells`
   row for B/cost, `balanced=false` (B has lower coverage), and `search_hint`
   naming B/cost; paste `search_hint` into `web_search` → READ accepted.
5. `add` a supported and a contradicts row for B/speed from two sources →
   `matrix` → READ a `⚠` token at B/speed, a `contested_cells` entry with both
   values/sources, and a non-empty `verdict_hint`; paste `verdict_hint` into
   `claim_verdict` → READ accepted.
6. `add` the missing B/cost row → `matrix` → READ `Coverage: 1.00`,
   `balanced=true`, `clean=false` only because B/speed is still contested;
   paste `outline_hint` into `answer_outline` → READ a section per dimension
   naming both options.
7. Resolve the contest (drop contradicts row via `clear`+re-seed, or set all
   rows supports) → `matrix` → READ `clean=true` and non-empty `draft_hint` /
   `review_hint`; paste `review_hint` into `answer_review` → READ accepted.
8. Edge/error: malformed `options`/`rows` JSON, an evidence row naming an
   undeclared option, bad `stance`, unknown op, >12 options → each READ a clean
   `success=False`; long rows + `max_options=1`, `max_dimensions=1`,
   `max_chars=6` → READ `truncated=true`.
9. Seed via `state_json` and `matrix` → READ the same grid as the tab-backed
   path (offline parity); `list` → READ it re-read from the tab; `clear` → READ
   empty; `{"list_tabs":true}` → confirm a single comparison_matrix tab;
   `{"close_tab":"<id>"}` → close it.

## Owning dept: **net**

Rationale: it is a coverage/balance gate on the research loop's evidence, beside
`evidence_matrix` (claim×source), `claim_verdict` (one claim) and
`evidence_sufficiency` (sub-question coverage) — offline, deterministic,
tab-state, stdlib, no I/O (sources are data only), no execution, no new shared
helper, emits params only. Queue rank: **third in `queues/net.md`**, behind the
two pending entries `contradiction_map` (finds claims that cannot both be true)
and `source_load_map` (finds claims leaning on one source): those two correct
*false conflict* and *false corroboration*; this one corrects *false
completeness* in comparison answers, the third way a well-evidenced-looking
answer misleads. It does not overlap `evidence_matrix` (different axes),
`source_compare` (no grid), `metric_reconcile` (one metric),
`evidence_sufficiency` (sub-questions, not cells), `question_intake` (parts, no
evidence) or `answer_outline`/`answer_draft`/`answer_review` (prose). Proposed
by ideate 2026-11-18.
