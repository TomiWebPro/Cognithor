# Proposal: `recipe_match` (media)

Status: accepted by gate (2026-11-18) — built by dept/media (commit ba4a42e; media-check #6715 3/3 PASS) and merged to main by gate (2026-11-18, merge 65c1586); live in `apps/recipe_match/`, checked off in `BATCH-QUEUE.md` and listed in README. See `proposals/README.md`.

## Purpose (the weakness)
"Composing existing apps" has become the best-served loop in the harness:
`capability_match` shortlists apps for a goal, `step_orderer`/`parallel_planner`
order and fan out, `plan_validate`/`plan_dryrun`/`step_check` validate, rehearse
and gate, `workflow`/`stage_digest`/`data_join` fan out, collect and merge,
`run_log`/`run_budget`/`failure_recovery`/`goal_gate` govern, and
`recipe_capture` (pending) turns a successful run into a saved recipe.

What is still missing is the **reuse half of the loop**. `recipe_book` stores
named recipes and `recipe_capture` (once built) will fill the library, but
nothing looks a saved recipe up for a new goal:

1. **A populated library is never searched.** Given "research a topic and write
   a cited answer", the agent does not ask "have I already saved a pipeline for
   this?" — it re-derives the step list from `capability_match` every turn. With
   context rebuilt each turn, that re-derivation is paid EVERY turn
   (VISION.md lens #3), and the previously working recipe goes unused.
2. **Recall is by memory, not by shape.** Even if the agent remembers a recipe
   name, it cannot tell which saved recipe best fits the current goal, or which
   parts of the goal no saved recipe covers — so it loads a near-match and then
   discovers at step 4 that a needed app is missing.
3. **No human-inspectable recommendation.** A person stepping into the
   simulator sees the recipe list but no "this goal → this recipe, these
   matching steps, these uncovered terms" view to approve before loading.

`recipe_match` is a deterministic, read-only **goal → saved-recipe recommender**:
from a goal string plus a capped recipe list (`recipe_book.list`/`export`
shape), score each recipe by weighted token overlap of the goal against its
title/name, app ids and step labels, emit capped ranked `matches` with reasons
and goal coverage, a `best` name, `gaps` (goal terms no recipe covers),
`trustworthy` (whether the top match covers the goal), and ready-to-paste
`recipe_book.load` and `plan_validate` params. No I/O, no execution, tab-state,
fully human-observable. It deliberately does not author recipes
(`capability_match`/`recipe_capture`), store them (`recipe_book`) or validate a
given plan (`plan_validate`).

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "recipe_match",
    "name": "Recipe Match",
    "description": (
        "Read-only goal-to-saved-recipe recommender for the compose loop: score "
        "a capped recipe_book-shaped list against a goal by weighted token "
        "overlap, emit ranked matches with reasons and goal coverage, a best "
        "name, uncovered goal gaps, a trustworthy flag and ready-to-paste "
        "recipe_book.load / plan_validate params. No execution, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🔎",
    "parameters": [
        {"name": "op", "type": "string", "description": "rank|clear (default rank).", "required": False, "default": "rank", "enum": ["rank", "clear"]},
        {"name": "goal", "type": "string", "description": "The user's goal / natural-language task to match.", "required": False},
        {"name": "recipes", "type": "list", "description": "List (or JSON string) of recipe descriptors: {name, title?, steps?:[{app_id,tab_label?,params?}]}. Same shape recipe_book.list/export emits.", "required": False},
        {"name": "known_apps", "type": "list", "description": "Optional app-id allowlist handed to plan_validate in validate_params.", "required": False},
        {"name": "min_score", "type": "integer", "description": "Minimum 0-100 score for a recipe to appear in matches (0-100).", "required": False, "default": 1},
        {"name": "max_recipes", "type": "integer", "description": "Max recipes consumed (1-60).", "required": False, "default": 30},
        {"name": "max_rows", "type": "integer", "description": "Max match/gap rows (1-60).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per goal/name/reason char cap (1-500).", "required": False, "default": 240},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a goal and a recipe list were parsed (no match is a valid finding).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "goal", "type": "string", "description": "Capped goal.", "required": False},
        {"name": "recipe_count", "type": "integer", "description": "Recipes consumed.", "required": False},
        {"name": "matches", "type": "list", "description": "Capped [{name,title,score,reasons,coverage,app_ids}] rows, best first.", "required": False},
        {"name": "best", "type": "string", "description": "Name of the top-ranked recipe (empty when none clears min_score).", "required": False},
        {"name": "coverage_pct", "type": "integer", "description": "Rounded percent of goal content tokens covered by the best recipe (0 when none).", "required": False},
        {"name": "gaps", "type": "list", "description": "Capped goal content tokens no consumed recipe covers.", "required": False},
        {"name": "trustworthy", "type": "boolean", "description": "True when a best exists and it covers all goal content tokens.", "required": True},
        {"name": "load_params", "type": "string", "description": "Capped ready-to-paste recipe_book.load params for best (or a capability_match hint when none).", "required": False},
        {"name": "validate_params", "type": "string", "description": "Capped ready-to-paste plan_validate params carrying best's steps (+ known_apps).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when recipes/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty goal, malformed recipes JSON, bad op or bad caps.", "required": False},
    ],
    "config_schema": [
        {"name": "min_score", "type": "integer", "label": "Min Score", "description": "Minimum 0-100 score to appear in matches (0-100).", "required": False, "default": 1},
        {"name": "max_recipes", "type": "integer", "label": "Max Recipes", "description": "Max recipes consumed (1-60).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per goal/name/reason cap (1-500).", "required": False, "default": 240},
    ],
}
```

## Handler plan (`handler.py`)
- Class `RecipeMatchHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`/`math`. No cross-app imports, no core edits, no I/O, no
  network, no execution, no recipe loading itself.
- **State:** last ranking echoed into this app's own tab via `_update_tabs`
  (tab-authoritative — no new `#115` global); `op=clear` resets. Harness keys
  trusted (#107); caps via `ctx.get_app_config` with in-action fallback.
- **Input:** require a non-empty `goal` for `op=rank`; char-cap it. Decode
  `recipes` from a JSON string or native list; cap to `max_recipes`; accept
  `steps` as a list or JSON string; char-cap name/title/labels. Each recipe need
  a non-empty unique `name` (duplicate → clean error). Empty/malformed recipes,
  bad op or bad caps → clean `success=False`, state unchanged.
- **Tokenize:** lowercase, `[a-z0-9_]+` tokens, drop a fixed stopword set (the
  same stopword-filtered-overlap approach `relevance_score`/`capability_match`
  use). Goal content tokens = unique remaining tokens. Recipe token bag = title
  tokens weighted 3, name tokens weighted 2, each step `app_id` (split on `_`)
  weighted 2, each step `tab_label` weighted 1 — capped and deduped with max
  weight per token.
- **Score:** `score = round(100 * matched_weight / (3 * max(1, len(goal_tokens))))`,
  clamped 0-100, where `matched_weight` sums the recipe weight of each goal
  token present in the recipe bag. `reasons` = capped `matched token (source)`
  strings naming where the token hit. `coverage` = percent of goal tokens
  matched. `app_ids` = capped unique step app ids. Sort by `(-score, name)` for
  a stable tie-break; drop rows below `min_score` (a zero-match result is a
  valid finding, `success=True`).
- **Best, gaps, trust:** `best` = top row's name (empty if none). `gaps` = capped
  goal content tokens absent from *every* consumed recipe bag. `coverage_pct` =
  best's coverage (0 when none). `trustworthy = best != "" and coverage_pct ==
  100` (no uncovered goal term).
- **Ready-to-paste hand-offs:**
  - `load_params` = `{"op":"load","name":<best>}` (the exact shape
    `recipe_book.load` accepts), or when no match, a capped hint to build a new
    recipe with `capability_match` + `plan_validate` instead of loading a wrong
    one.
  - `validate_params` = `{"steps":<best.steps>,"known_apps":<known_apps or []>}`
    (the exact shape `plan_validate` accepts), so the recalled recipe is
    validated before it is loaded/run.
- **generate_interface:** `interface.build_interface` — header
  `[recipe_match] (label)`, `Goal: <goal>`, `Recipes: <n>  Matches: <n>  Best:
  <name or ->  Coverage: <n>%  Trustworthy: <bool>`, capped
  `<score> <name> — <reason> [apps: ...]` rows and capped `Gap: <token>` /
  `Next:` lines via `output.truncate_lines` (~50 lines). Empty hint:
  `execute with {"op":"rank","goal":"...","recipes":[{name,steps:[...]}]}`.
- **get_action_summary:** `recipe_match: <op> -> recipes=<n> matches=<n> best=<name> trustworthy=<bool>`.
- **Safety:** deterministic, tab-state only, read-only on other tabs, no
  filesystem/DB/network/shell I/O, no secrets, bounded recipes/rows/chars.
  Never loads or runs a recipe itself — the agent/human pastes the hand-off
  after review. No new shared helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `recipe_match`,
   `recipe_book`, `plan_validate` (and seed the library with 3 recipes via
   `recipe_book.save` first so the list is real).
2. `{"open_app":"recipe_match","params":{}}` → READ header + "rank" hint.
3. Export the library (`recipe_book.export`) and paste it as `recipes`; rank a
   goal like "research a topic and write a cited answer" → READ capped ranked
   `matches` with scores/reasons/app_ids, a `best` name, `coverage_pct`, and
   `trustworthy`; READ `load_params` and `validate_params`.
4. Paste `load_params` into `recipe_book` (`load`) → READ the recalled recipe's
   steps; paste `validate_params` into `plan_validate` → READ the validation
   verdict for those steps.
5. Gap path: rank a goal containing a term no saved recipe has (e.g. "translate
   to French") → READ that token in `gaps`, reduced `coverage_pct`,
   `trustworthy=false`, but still a `best` and a `load_params`.
6. No-match path: `{"min_score":90}` on a weak goal → READ empty `matches`,
   `best=""`, a `capability_match` "build a new recipe" hint in `load_params`,
   and `success=True`.
7. `known_apps` supplied → READ it carried into `validate_params`; omit it →
   READ `known_apps: []`.
8. Error paths: empty `goal`, malformed `recipes` JSON, duplicate recipe name,
   `{"op":"nope"}` → each READ a clean `success=False`; `{"max_recipes":1,
   "max_chars":5}` → READ `truncated=true`.
9. `{"op":"clear"}` → READ empty; `{"list_tabs":true}` → confirm a single
   recommend tab; `{"close_tab":"<id>"}` → close it.

## Owning dept: **media**
Rationale: it is compose/assembly work beside `recipe_book`, `recipe_capture` and
`capability_match`, consumes the shapes those apps already emit, and is
tab-state only with no I/O or new shared helper. Queue rank: **second in the
media queue — directly behind `recipe_capture` (first)**, which populates the
library this searches; media carries the deepest pending backlog, but this cheap
offline recommender closes the reuse half of the compose loop
(capture → store → *find* → load → validate), removing the per-turn recipe
re-authoring VISION.md lens #3 calls out. It does not overlap
`capability_match` (selects apps to author a new recipe), `recipe_book`
(storage only), `recipe_capture` (creation only) or `plan_validate` (validates a
given plan).
