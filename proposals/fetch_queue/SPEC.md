# Proposal: `fetch_queue` (net)

Status: accepted by gate (2026-11-18) — built by dept/net (commit 9a5df88, sync 9249ff8) and merged to main by gate (2026-11-18, merge 6690dc8); live in `apps/fetch_queue/`, checked off in `BATCH-QUEUE.md` and listed in README (117 apps). net-check #7036's verifier flagged FAIL although that run's own verification output was all-green (manifest/handler contract, open→execute→READ context, no simulator drift); gate independently confirmed the manifest/handler contract and the post-merge `python3 tests/sim_observe.py` (exit 0, all manifests OK, 117-app catalog incl. fetch_queue) is the final proof. See `proposals/README.md`.

## Purpose (the weakness)

The research loop now has strong *front-end* apps, but the hand-off from
"ranked candidates" to "actual fetches" is still improvised every turn:

1. **Candidates are pooled and ranked, then ignored until the next turn.**
   `search_pool` merges search tabs and dedupes URLs, `source_rank` scores
   authority/freshness and `relevance_score` scores topical fit — but each emits
   a *list*. Nothing converts those lists into a bounded, ordered batch of
   `fetch_url` calls, so the agent re-reads the ranked list on every context
   rebuild and picks hits by gut feel (VISION.md lens #3 — every wasted token
   is paid on EVERY turn).
2. **Already-visited sources are re-fetched.** `source_notebook` records what
   was read, but a fresh ranking pass does not consult it, so the same URL (or
   the same page with a `utm_*` tag / trailing slash / different fragment) is
   fetched again — burning `run_budget` fetches and producing duplicate notes.
   This waste is called out in the `search_pool` and `source_notebook` specs but
   neither app closes the loop.
3. **No sub-question coverage in the fetch decision.** `query_planner` /
   `question_intake` produce sub-questions and `evidence_sufficiency` scores
   them, but nothing says "this batch covers q1 and q3, q2 is still uncovered",
   so an agent can spend its whole fetch budget on one well-ranked sub-question
   and ship an answer with a silent hole.
4. **The stop signal is not connected to the queue.** `evidence_saturation`
   reports diminishing returns and `evidence_sufficiency` reports stop/go, but
   there is no app that says "no useful candidates remain → stop fetching and
   move to synthesis".

`fetch_queue` is a deterministic, offline **budgeted fetch planner** for the
research loop. Given a capped `candidates_json` list
(`{id, url, title?, snippet?, score?, reason?, query?, subquestion_id?, type?}`
— the `source_rank` / `relevance_score` / `search_pool` shape), a capped
`visited_json` list of already-fetched URLs (the `source_notebook` shape), an
optional `questions_json` sub-question list (`{id, text, weight?}` — the
`question_intake` / `evidence_sufficiency` shape) and a fetch `budget`, it
canonicalizes URLs, skips visited/duplicate/low-value candidates, allocates the
remaining slots across sub-questions by a declared `strategy`, and emits an
ordered `queue` with a ready-to-paste `fetch_url` params batch, a `skipped`
list with reasons, per-sub-question `coverage`, an `exhausted` flag and a
`stop_hint` when no useful candidate remains. `op=plan` scores supplied data;
`op=record` marks a batch as fetched; `list`/`clear` manage the visited
registry. Stdlib `json`/`re`/`urllib.parse`, tab-state, no network/file/shell
I/O — it only emits params for the **existing** `fetch_url` app.

Distinct from `source_rank` (per-source authority score, no budget/visited/
coverage), `relevance_score` (per-result topical score), `search_pool` (URL
dedup + per-query yield, no fetch allocation), `source_notebook` (records, never
plans), `evidence_saturation`/`evidence_sufficiency` (stop signals, no queue),
`run_budget` (generic resource ledger, no candidate/URL logic) and `fetch_url`
(executes a fetch — this app never leaves the harness).

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "fetch_queue",
    "name": "Fetch Queue",
    "description": (
        "Deterministic offline budgeted fetch planner for the research loop: "
        "dedupe/canonicalize ranked source candidates, skip already-visited "
        "URLs, allocate a capped fetch budget across sub-questions by a declared "
        "strategy, emit an ordered fetch_url params batch with skip reasons and "
        "coverage, plus a stop hint when no useful candidate remains. Stdlib, "
        "tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "📥",
    "parameters": [
        {"name": "op", "type": "string", "description": "plan|record|list|clear (default plan). plan builds a batch from supplied data; record marks a batch's URLs as visited.", "required": False, "default": "plan", "enum": ["plan", "record", "list", "clear"]},
        {"name": "candidates_json", "type": "string", "description": "JSON list of {id,url,title?,snippet?,score?,reason?,query?,subquestion_id?,type?} (source_rank/relevance_score/search_pool shape).", "required": False, "default": "[]"},
        {"name": "visited_json", "type": "string", "description": "JSON list of already-fetched URLs (strings) or {url,...} rows (source_notebook shape). Merged into the visited registry for this op.", "required": False, "default": "[]"},
        {"name": "questions_json", "type": "string", "description": "JSON list of {id,text,weight?} sub-questions (question_intake/evidence_sufficiency shape).", "required": False, "default": "[]"},
        {"name": "budget", "type": "integer", "description": "Max fetches in this batch (1-20, default 5).", "required": False, "default": 5},
        {"name": "strategy", "type": "string", "description": "coverage|score|round_robin (default coverage). coverage spreads slots across sub-questions by weight then score; score takes top-N by score; round_robin rotates by originating query.", "required": False, "default": "coverage", "enum": ["coverage", "score", "round_robin"]},
        {"name": "min_score", "type": "string", "description": "Drop candidates whose supplied score is below this floor (0-100, default 0). Candidates with no score are kept.", "required": False, "default": "0"},
        {"name": "batch", "type": "string", "description": "For record: JSON list of URLs (or queue rows) fetched this batch; stored in the visited registry.", "required": False},
        {"name": "state_json", "type": "string", "description": "Capped JSON seed/transplant of the visited registry {urls,count}; wins over tab state when supplied.", "required": False},
        {"name": "max_rows", "type": "integer", "description": "Max rows per output list (1-50, default 20).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per title/reason/why/url char cap (1-500, default 200).", "required": False, "default": 200},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op ran (an empty queue / uncovered question is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "budget", "type": "integer", "description": "Fetch budget for this plan.", "required": False},
        {"name": "strategy", "type": "string", "description": "Allocation strategy applied.", "required": False},
        {"name": "candidate_count", "type": "integer", "description": "Candidates consumed after parsing.", "required": False},
        {"name": "planned_count", "type": "integer", "description": "Fetches placed in the queue (<= budget).", "required": False},
        {"name": "skipped_count", "type": "integer", "description": "Candidates skipped (visited/duplicate/low_score/no_subquestion).", "required": False},
        {"name": "exhausted", "type": "boolean", "description": "True when planned_count == budget (full batch).", "required": False},
        {"name": "queue", "type": "list", "description": "Capped [{id,url,title,score,reason,subquestion_id,why}] rows in fetch order.", "required": False},
        {"name": "fetch_params_json", "type": "string", "description": "Ready-to-paste JSON list of fetch_url params (one per queued row), in order.", "required": False},
        {"name": "skipped", "type": "list", "description": "Capped [{id,url,reason}] rows explaining each skip.", "required": False},
        {"name": "coverage", "type": "list", "description": "Capped [{subquestion_id,text,planned,visited,uncovered}] rows.", "required": False},
        {"name": "uncovered_ids", "type": "list", "description": "Capped ids of sub-questions with no queued and no visited source.", "required": False},
        {"name": "stop_hint", "type": "string", "description": "Ready-to-paste evidence_saturation / evidence_sufficiency / query_planner params when no useful candidate remains (or when a sub-question is uncovered).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when candidates/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, empty candidates (for plan), bad budget/min_score/strategy or unknown op.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the planner (runner-injected).", "required": False},
        {"name": "state_json", "type": "string", "description": "Full capped JSON visited registry; pass back via state_json for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "budget", "type": "integer", "label": "Fetch Budget", "description": "Max fetches per batch (1-20).", "required": False, "default": 5},
        {"name": "strategy", "type": "string", "label": "Strategy", "description": "coverage|score|round_robin.", "required": False, "default": "coverage"},
        {"name": "min_score", "type": "string", "label": "Min Score", "description": "Drop supplied scores below this floor (0-100).", "required": False, "default": "0"},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Maximum rows per output list (1-50).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per text/reason/hint char cap (1-500).", "required": False, "default": 200},
    ],
}
```

## Handler plan (`handler.py`)

- Class `FetchQueueHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`/`urllib.parse`. No cross-app imports, no core edits, no
  network/file/shell I/O, no fetch execution — it only emits params for the
  existing `fetch_url` app.
- **State:** the visited URL registry lives in this app's own tab via
  `_update_tabs` (tab-authoritative — no new module global, no #115 instance);
  `state_json` is an explicit seed/transplant for self-tab read-back (the
  `claim_cluster` pattern). `visited_json` on any op is merged into the
  registry. `op=clear` resets. Harness keys trusted; caps/budget via
  `ctx.get_app_config` (`_app_config_from`) with in-action fallback.
- **Canonical URL (deterministic):** mirror the documented `search_pool`
  convention — scheme/host lowercase, drop fragment, drop `utm_*` / tracking
  params, drop trailing slash. A candidate is `visited` when its canonical URL
  is in the registry; a repeat canonical URL within the same candidate list is
  `duplicate`. A supplied `score` below `min_score` is `low_score`. All loops
  bounded by `max_rows`/`budget`.
- **Sub-question attribution:** use explicit `subquestion_id` when present;
  otherwise score token overlap between the candidate's `title`/`snippet` and
  each question's `text` (stopword-filtered), assign the best above a fixed
  floor, else `no_subquestion` (skipped, never silently assigned). A candidate
  may also carry `query`, used only by `round_robin`.
- **Allocation:** `coverage` sorts sub-questions by `weight` desc then id,
  deals one best-scoring candidate to each in turn, then fills remaining slots
  by score; `score` takes the top `budget` by supplied score with stable
  tie-break by id; `round_robin` rotates candidates by `query` then score.
  `queue` rows carry a short `why` (which question / authority / relevance cue
  won). `exhausted = planned_count == budget`.
- **Coverage & stop:** for each question, count `planned` and `visited` sources
  and flag `uncovered` when both are zero; collect ids into `uncovered_ids`.
  `stop_hint` is a ready-to-paste `evidence_saturation.params` (when the queue
  is empty / all candidates were low-value) or a
  `query_planner.add_query` / `evidence_sufficiency.assess` sketch for an
  uncovered question — never a fabricated "done" signal.
- **Handoff:** `fetch_params_json` is a JSON list of `fetch_url` params
  (`{url, max_chars,...}`) aligned to `queue`, so the agent can fan the batch
  out with one paste; `op=record` stores the batch's canonical URLs so the next
  `plan` skips them.
- **generate_interface:** `interface.build_interface` — header
  `[fetch_queue] (label)`, line `Budget: <b>  Planned: <p>  Skipped: <s>  Uncovered: <u>  Exhausted: <bool>`,
  capped `<id> <url> -> q<sub> (<why>)` queue rows, capped `Skip:` / `Coverage:`
  / `Next:` lines via `output.truncate_lines` (~50 lines). Empty hint:
  `execute with {"candidates_json":[{...}],"questions_json":[{...}]}`.
- **get_action_summary:** `fetch_queue: <op> -> planned=<p> skipped=<s> uncovered=<u> exhausted=<bool>`.
- **Safety:** deterministic, tab-state only, read-only on other tabs, no
  network/file/shell I/O, no fetch execution, no secrets; bounded
  candidates/budget/rows/chars; never mutates or runs another app, never claims
  a sub-question covered without a queued or visited source. No new shared
  helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)

1. `python main.py -s` → select agent → install/enable `fetch_queue`,
   `fetch_url`, `source_rank`, `relevance_score`, `search_pool`,
   `source_notebook`, `question_intake`, `evidence_sufficiency`,
   `evidence_saturation`.
2. `{"open_app":"fetch_queue","params":{}}` → READ header + "provide
   candidates_json / questions_json" hint.
3. `plan` with 8 candidates across 3 sub-questions, two sharing a canonical URL
   (one with `?utm_source=x`), one already in `visited_json`, one with
   `score=5` and `min_score="10"`, `budget=3`, `strategy=coverage` → READ
   `candidate_count=8`, `planned_count=3`, `planned` queue spread over the three
   sub-questions, `skipped` rows naming visited/duplicate/low_score, and
   `exhausted=true`.
4. READ `fetch_params_json`; paste into `fetch_url` → READ accepted params for
   each queued URL. READ `coverage`; confirm no `uncovered_ids` for the covered
   questions.
5. `strategy=score` with the same data → READ the queue re-ordered by supplied
   score (coverage no longer forced); `strategy=round_robin` with `query` tags →
   READ rotation by query.
6. `op=record` with the queue URLs → READ them added to the visited registry;
   re-run the same `plan` → READ those rows now skipped as `visited`.
7. Omit `subquestion_id` and give a question whose text overlaps a candidate's
   snippet → READ that candidate attributed via token overlap; give a candidate
   with no overlap → READ `no_subquestion` skip, never a guessed assignment.
8. `questions_json` with a fourth sub-question no candidate matches → READ
   `uncovered_ids` naming it and a `stop_hint` pasteable into
   `query_planner.add_query` / `evidence_sufficiency.assess`. Empty candidates →
   READ a `stop_hint` pasteable into `evidence_saturation`.
9. Edge/error: malformed `candidates_json`/`visited_json`/`questions_json`,
   empty candidates for `plan`, bad `budget`/`min_score`/`strategy`, unknown op
   → each READ a clean `success=False`; `budget=1`, `max_rows=1`,
   `max_chars=6` → READ `truncated=true`.
10. `{"list_tabs":true}` → confirm a single fetch_queue tab; `{"close_tab":"<id>"}`
    → close it.

## Owning dept: **net**

Rationale: it is the missing *allocation* step of the research loop, beside
`search_pool`, `source_rank`, `relevance_score`, `source_notebook` and the
stop-signal apps — offline, deterministic, tab-state, stdlib, no I/O, no
execution, no new shared helper, and it emits params only for the existing
`fetch_url`. Queue rank: **first in the net queue** (ahead of the now-built
`metric_recompute` / `source_dedup` lines) — every research answer spends its
fetch budget somewhere, and today that choice is re-made by eye each turn with
no dedupe against what was already read and no sub-question coverage check, so
this cheap planner both saves fetches and closes silent coverage holes. It does
not overlap `source_rank` (authority score), `relevance_score` (topical fit),
`search_pool` (URL dedup), `source_notebook` (recording), the stop-signal apps
(no queue), `run_budget` (generic resource ledger) or `fetch_url` (execution).
Proposed by ideate 2026-11-18.
