# Proposal: `capability_match` (media)

Status: accepted by gate (2026-11-18) — built by dept/media (commit 51b9e34; media-check #6754 PASS) and merged to main by gate (2026-11-18, merge ada199e); live in `apps/capability_match/`, checked off in `BATCH-QUEUE.md` and listed in README. Gate's post-merge `tests/sim_observe.py` (exit 0, all manifests OK, 89 catalog apps) is the final proof. See `proposals/README.md`.

## Purpose (the weakness)
"Composing existing apps" is where agents are weakest, and with 60+ apps the
first failure is **selection, not execution**:

1. **The agent cannot see the catalog it owns.** Discovery is automatic and the
   catalog lives in `README.md`/manifests, but context is rebuilt every turn
   from a deliberately lean `generate_interface()` (VISION.md lens #3) — so the
   agent plans from memory, misses the app that already does the job, and
   reimplements it with `terminal`/`python_sandbox`.
2. **The compose stack starts too late.** `recipe_book` stores recipes the agent
   already wrote; `plan_validate` validates a supplied step list; `plan_dryrun`
   rehearses it; `step_check`/`contract_diff` check it. None answers "which of
   the available apps should I even put in the plan for *this* goal?" — an
   invalid plan is rejected by `plan_validate` only after it was improvised.
3. **No visibility into coverage gaps.** When no app covers a goal term, the
   agent has no signal; it silently assumes capability exists and fails at run
   time.
4. **No ready-to-paste seed.** Even after picking apps mentally, the
   `recipe_book.save` / `plan_validate` params are retyped every turn.

`capability_match` is a deterministic, read-only **goal→app shortlist** for
composing apps: paste the app catalog once (`catalog_json` of
`{app_id, name?, description?, dept?}` descriptors — same descriptor approach as
`context_audit`, no manifest I/O), give a goal, and score every app by weighted
token overlap of the goal against its id/name/description; emit a capped ranked
`matches` list with reasons, a `selected` shortlist, an ordered `steps` skeleton
(dept-phase order: net → media → dev → mem → fs, then score), uncovered goal
`gaps`, and ready-to-paste `recipe_book.save` and `plan_validate` params. Stdlib
`json`/`re`, tab-state, no I/O, fully human-observable in the simulator. Distinct
from `recipe_book` (stores known recipes), `plan_validate`/`plan_dryrun`
(validate/rehearse a given plan), `workflow` (runs a known chain) and
`relevance_score` (scores search results against a goal). No new shared helper.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "capability_match",
    "name": "Capability Match",
    "description": (
        "Deterministic read-only goal-to-app shortlist for composing apps: "
        "score a pasted app catalog by weighted token overlap with a goal, emit "
        "a capped ranked match list, a selected shortlist, a dept-phased step "
        "skeleton, uncovered goal gaps and ready-to-paste recipe_book/plan_"
        "validate params. Stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧭",
    "parameters": [
        {"name": "op", "type": "string", "description": "set_catalog|match|add_app|list|clear (default match).", "required": False, "default": "match", "enum": ["set_catalog", "match", "add_app", "list", "clear"]},
        {"name": "goal", "type": "string", "description": "Free-text goal to match against the catalog (primary input for op=match).", "required": False, "default": ""},
        {"name": "catalog_json", "type": "string", "description": "JSON list of {app_id, name?, description?, dept?} descriptors for op=set_catalog / a one-shot match.", "required": False, "default": "[]"},
        {"name": "apps_text", "type": "string", "description": "Raw catalog fallback: one 'app_id — description' per line (used when catalog_json is empty).", "required": False, "default": ""},
        {"name": "add_json", "type": "string", "description": "JSON descriptor to append for op=add_app.", "required": False, "default": "{}"},
        {"name": "boost_json", "type": "string", "description": "JSON {term: weight} term boosts (default {}).", "required": False, "default": "{}"},
        {"name": "catalog_state", "type": "string", "description": "Capped JSON seed/transplant of the catalog; wins over tab state when supplied.", "required": False},
        {"name": "min_score", "type": "number", "description": "Minimum score to include a match (0-100, default 0.5).", "required": False, "default": 0.5},
        {"name": "stopwords", "type": "boolean", "description": "Drop a fixed English stopword set when tokenizing (default true).", "required": False, "default": True},
        {"name": "max_apps", "type": "integer", "description": "Max catalog apps retained (1-200, default 100).", "required": False, "default": 100},
        {"name": "max_matches", "type": "integer", "description": "Max match rows emitted (1-40, default 12).", "required": False, "default": 12},
        {"name": "max_steps", "type": "integer", "description": "Max step-skeleton rows (1-30, default 10).", "required": False, "default": 10},
        {"name": "max_chars", "type": "integer", "description": "Per reason/description char cap (1-1000, default 200).", "required": False, "default": 200},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when scoring completed or a catalog op applied (empty matches are valid).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "goal", "type": "string", "description": "Goal as resolved.", "required": False},
        {"name": "catalog_size", "type": "integer", "description": "Apps in the catalog (capped).", "required": False},
        {"name": "matches", "type": "list", "description": "Capped [{app_id, score, matched_terms, dept, reason}] rows sorted by score desc then app_id.", "required": False},
        {"name": "selected", "type": "list", "description": "Capped shortlist of app_ids at/above min_score (top matches).", "required": False},
        {"name": "steps", "type": "list", "description": "Dept-phased step skeleton [{app_id, role, params:{}}] (capped).", "required": False},
        {"name": "gaps", "type": "list", "description": "Goal terms no catalog app matched (capped); a 'no app covers X' signal.", "required": False},
        {"name": "recipe_params", "type": "dict", "description": "Ready-to-paste recipe_book params {op:'save', name:<short goal>, steps_json:<steps>} (empty when no matches).", "required": False},
        {"name": "validate_params", "type": "dict", "description": "Ready-to-paste plan_validate params {steps:[{app_id, params:{}}, ...]} from the skeleton.", "required": False},
        {"name": "apps", "type": "list", "description": "Capped [{app_id, dept}] rows for op=list.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when catalog/matches/steps/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, missing goal or bad min_score.", "required": False},
    ],
    "config_schema": [
        {"name": "min_score", "type": "number", "label": "Min Score", "description": "Minimum score to include a match (0-100).", "required": False, "default": 0.5},
        {"name": "stopwords", "type": "boolean", "label": "Use Stopwords", "description": "Drop fixed stopwords when tokenizing.", "required": False, "default": True},
        {"name": "max_matches", "type": "integer", "label": "Max Matches", "description": "Maximum match rows emitted (1-40).", "required": False, "default": 12},
        {"name": "max_steps", "type": "integer", "label": "Max Steps", "description": "Maximum skeleton rows (1-30).", "required": False, "default": 10},
    ],
}
```

## Handler plan (`handler.py`)
- Class `CapabilityMatchHandler(AppHandler)`; imports only
   `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
   No cross-app imports, no core edits, no file/shell/network I/O, no manifest
   reads, no writes to other tabs.
- **State:** the catalog is echoed into this app's own tab via `_update_tabs`
   (tab-authoritative — no new #115 global). `catalog_state` wins for
   seed/transplant; `op=clear` resets. Harness keys trusted/injected (#107); caps
   via `ctx.get_app_config` with an in-action fallback.
- **Input:** `catalog_json` / `add_json` / `boost_json` must parse to their
   declared JSON shapes; `apps_text` lines are parsed as `app_id — description`.
   Each descriptor needs a non-empty string `app_id`; all text is char-capped;
   `dept` defaults to `''`. Malformed JSON, a missing `goal` on `match`, or a bad
   `min_score` is a clean `success=False` error.
- **Tokenizing:** lowercase, split on non-alphanumerics, keep tokens length >= 3,
   drop a fixed stopword set when `stopwords=true`. App tokens come from
   `app_id` (underscores/camel split), `name` and `description`. Deterministic,
   stdlib only.
- **Scoring:** for each goal term, `+1.0` per matched app term (id match `+2.0`),
   multiplied by any `boost_json` weight; normalize by `sqrt(number of goal
   terms)` so long goals do not dominate; round to 3 decimals; validate
   `min_score` in [0,100] with a NaN guard. Sort by score desc then `app_id`,
   cap at `max_matches`. `matched_terms` and a char-capped `reason` (which goal
   terms hit) are emitted per row.
- **Skeleton:** `selected` = top matched ids at/above `min_score` (capped).
   `steps` order those ids by a fixed dept phase map (`net=0, media=1, dev=2,
   mem=3, fs=4, unknown=5`) then descending score; each row is
   `{app_id, role:<reason>, params:{}}`, capped at `max_steps`. `gaps` = goal
   terms that hit no app at all (a "no app covers this" signal).
- **Hand-off:** `recipe_params = {"op":"save","name":<char-capped short goal>,
   "steps_json":<steps>}` for `recipe_book`; `validate_params = {"steps":[
   {"app_id":...,"params":{}},...]}` for `plan_validate`. Both empty when there
   are no matches. Neither app is imported.
- **generate_interface:** `interface.build_interface` — header
   `[capability_match] (label)`, `Goal: <goal>  Catalog: <n>  Matches: <m>
   Steps: <s>  Gaps: <g>`, capped `N. <app_id> <score> — <reason>` rows, a
   `Next: <recipe_params>` hint and a `Gaps: <gaps>` note via
   `output.truncate_lines` (~50 lines). Empty hint:
   `execute with {"op":"set_catalog","catalog_json":"[{\"app_id\":\"fetch_url\",\"description\":\"fetch a URL\"}]"}`.
- **get_action_summary:**
   `capability_match: matches=<m> steps=<s> gaps=<g>`.
- **Safety:** deterministic, read-only, stdlib only (`json`/`re`/`math`); no I/O,
   no writes, no execution, no network, no secrets (all text char-capped and
   echoed only into capped rows). Bounded catalog/matches/steps/chars; never
   mutates a tab other than its own. No new shared helper (reuses
   `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `capability_match`.
2. `{"open_app":"capability_match","params":{}}` → READ header + "Not executed yet"
   hint.
3. `{"op":"set_catalog","catalog_json":"[{\"app_id\":\"web_search\",\"description\":\"search the web\"},{\"app_id\":\"fetch_url\",\"description\":\"fetch a URL\"},{\"app_id\":\"evidence_matrix\",\"description\":\"map evidence to questions\"},{\"app_id\":\"answer_draft\",\"description\":\"compose a cited answer\"},{\"app_id\":\"terminal\",\"description\":\"run a jailed command\"}]"}` →
   READ `catalog_size=5` and rows via `{"op":"list"}`.
4. `{"goal":"search the web, fetch sources and draft a cited answer"}` → READ a
   capped ranked `matches` list (web_search/fetch_url/answer_draft high), a
   `selected` shortlist, a dept-phased `steps` skeleton (net apps before media),
   `recipe_params` and `validate_params`, and a `gaps` note.
5. Paste `recipe_params` into `recipe_book` and `validate_params` into
   `plan_validate` → READ the recipe saved and the plan validated (hand-off
   checks).
6. `{"add_json":"{\"app_id\":\"source_rank\",\"dept\":\"net\",\"description\":\"prioritize sources\"}"}`
   then re-match "prioritize sources" → READ the new app ranked top.
7. `{"op":"set_catalog","apps_text":"web_search — search the web\nfetch_url — fetch a URL"}`
   → READ `catalog_size=2` from the raw-text fallback.
8. `{"goal":"quantum teleportation benchmark","boost_json":"{\"benchmark\":3}"}` →
   READ `gaps` for unmatched terms and the boost reflected in scores.
9. `{"goal":"fetch"}` with an empty catalog → READ empty `matches`/`steps` and
   empty hand-offs; `{"goal":"fetch"}`, `{"min_score":200}` and `{"catalog_json":"not json"}`
   → READ clean `success=False` errors.
10. `{"max_matches":1}` / `{"max_steps":1}` / `{"max_chars":30}` on the wider
    goal → READ `truncated=true` and capped rows; `{"op":"clear"}` → header reset.
11. `{"list_tabs":true}` → confirm `_update_tabs` kept a single matcher tab;
    `{"close_tab":"<id>"}` → close loop.

## Owning dept: **media**
Rationale: it is the front door of the compose loop, beside `recipe_book`
(stores known recipes), `plan_validate`/`plan_dryrun` (validate/rehearse a given
plan), `workflow` (runs a known chain) and `relevance_score` (ranks search
results, not apps) — deterministic stdlib, tab-state, no I/O, no new shared
helper. Queue rank: **first in the media queue** — ahead of `step_check`,
`contract_diff`, `contract_ledger`, `param_bridge` and `plan_dryrun`. The
already-ranked apps assume a step list exists and make it valid, observable and
resumable, but with 60+ apps the agent still picks steps from memory, misses
existing apps and rebuilds the recipe each turn; this cheap selector turns a
goal plus a pasted catalog into a shortlist, a skeleton and ready-to-paste
`recipe_book`/`plan_validate` params, so the rest of the compose stack has a
correct plan to work on. Distinct from `recipe_book` (no selection) and
`plan_validate` (no app discovery). Note: uses the same descriptor-list approach
as `context_audit` — no manifest reads, no new shared helper. Proposed by ideate
2026-11-18; pending gate acceptance / not built.
