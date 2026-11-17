# Proposal: `recipe_book` (media)

Status: accepted by gate (2026-11-17) — built by dept/media and merged to main by gate (2026-11-17); live in `apps/recipe_book/`. See `proposals/README.md`.

## Purpose (the weakness)
For **composing existing apps**, `workflow` can fan out a custom multi-app
pipeline, and `stage_digest`, `data_join` and `task_board` collect, merge and
plan around it. But there is no **reusable recipe library**. Every composition
starts from scratch: the agent retypes a long `stepsJson` blob (the
`{app_id, tab_label?, params?}` list `workflow` accepts) on every turn, which
burns context and invites small copy errors, and there is no place to keep a
pipeline that a human can inspect, audit and reuse.

`recipe_book` is a tiny per-agent **recipe store held entirely in tab state**
(the same pattern as `task_board`/`data_join`): save a named recipe from a list
of workflow-compatible steps, list/load/export/delete/clear it. `export` emits a
capped `stepsJson` string that drops straight into `workflow` with
`recipe=custom`, closing the plan → run → reuse loop. It is fully
human-observable in the simulator, deterministic, bounded, and needs no
filesystem/DB I/O or new shared helper. It is deliberately distinct from
`workflow` (runs a recipe), `task_board` (a progress checklist), and
`stage_digest` (collects results).

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "recipe_book",
    "name": "Recipe Book",
    "description": (
        "Per-agent library of named multi-app recipes held in tab state: "
        "save/list/load/export/delete/clear workflow-compatible step lists. "
        "export emits a stepsJson string ready for workflow(recipe=custom), "
        "so composed pipelines are reusable and human-inspectable. No I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "📒",
    "parameters": [
        {"name": "op", "type": "string", "description": "save|list|load|export|delete|clear (default list).", "required": False, "default": "list", "enum": ["save", "list", "load", "export", "delete", "clear"]},
        {"name": "name", "type": "string", "description": "Recipe name for save/load/export/delete.", "required": False, "default": ""},
        {"name": "title", "type": "string", "description": "Optional display title for op=save.", "required": False, "default": ""},
        {"name": "steps", "type": "list", "description": "List of {app_id, tab_label?, params?} steps for op=save.", "required": False, "default": []},
        {"name": "recipes", "type": "list", "description": "Seed {name, title, steps} list when opening/init.", "required": False, "default": []},
        {"name": "max_recipes", "type": "integer", "description": "Recipe cap (max 20).", "required": False, "default": 10},
        {"name": "max_steps", "type": "integer", "description": "Steps per recipe (max 8, matches workflow).", "required": False, "default": 8},
        {"name": "max_chars", "type": "integer", "description": "Cap on exported stepsJson chars (max 12000).", "required": False, "default": 6000},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op was applied.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "recipes", "type": "list", "description": "Capped [{name, title, step_count}] summaries.", "required": False},
        {"name": "recipe_count", "type": "integer", "description": "Number of saved recipes.", "required": False},
        {"name": "loaded", "type": "list", "description": "Steps of the loaded/named recipe.", "required": False},
        {"name": "steps_json", "type": "string", "description": "Capped stepsJson string for workflow(recipe=custom).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "Whether recipes/steps/JSON were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty name, unknown recipe or invalid op/steps.", "required": False},
    ],
    "config_schema": [
        {"name": "max_recipes", "type": "integer", "label": "Max Recipes", "description": "Maximum saved recipes (1-20).", "required": False, "default": 10},
        {"name": "max_steps", "type": "integer", "label": "Max Steps", "description": "Maximum steps per recipe (1-8).", "required": False, "default": 8},
    ],
}
```

## Handler plan (`handler.py`)
- Class `RecipeBookHandler(AppHandler)`; imports only `AppHandler` and
  `apps._lib.*` (`interface`, `output`). No cross-app imports, no core edits,
  no I/O, no new shared helper.
- **State:** `recipes` = `{name: {"title": str, "steps": [ {app_id,
  tab_label?, params?} ]}}` read from `params`; after each op return
  `_update_tabs` rewriting this app's own tab params with the new state under
  the same `_tab_label`, so it survives the per-turn context rebuild (same
  pattern as `task_board`/`data_join`). Per-agent, per-tab; no shared state.
- **execute(params):** load/seed recipes; apply `op`:
  - `save` → validate non-empty `name` and a `steps` list of flat step dicts
    (`app_id` string required; optional `tab_label`/`params` dict); cap steps,
    store/overwrite under `name`,
  - `list` → no mutation, compute capped summaries,
  - `load`/`export` → fetch by `name` (unknown name → `success=False, error`);
    `export` serialises `steps` with `json.dumps(..., ensure_ascii=False,
    separators=(",", ":"))` and `output.truncate_text(max_chars)` into
    `steps_json`,
  - `delete` → remove `name`; `clear` → empty store.
  Cap `max_recipes`/`max_steps`/step text; set `truncated`. Invalid
  op/empty name/bad steps → clean `success=False, error`, state unchanged.
- **generate_interface:** `interface.build_interface` — header
  `[recipe_book] (label)`, `N recipes` line, a compact `name — title (S steps)`
  list, and an exported `stepsJson` preview (`output.truncate_lines`, cap ~30
  lines). Empty hint: `execute with {"op": "save", "name": "...", "steps": [...]}`.
- **get_action_summary:** `recipe_book: <op> <name> -> N recipes (truncated?)`.
- **Safety:** deterministic, in-memory-only (tab state), no network/filesystem,
  no code execution, no secrets in code; bounded recipes/steps/chars. Step
  `params` are user-supplied text and are capped like `task_board` step text.
  No new shared helper needed.

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `recipe_book`.
2. `{"open_app": "recipe_book", "params": {}}` → READ context: header +
   `0 recipes` + "Not executed yet" hint.
3. `{"command": "execute", "app_id": "recipe_book", "action": {"op": "save", "name": "scan_fix", "title": "Scan and fix", "steps": [{"app_id": "file_search", "tab_label": "find", "params": {"pattern": "*.py"}}, {"app_id": "read_from_file", "tab_label": "read", "params": {}}, {"app_id": "text_diff", "tab_label": "verify", "params": {}}]}}`
   → READ `1 recipes`, `scan_fix — Scan and fix (3 steps)`.
4. `{"op": "export", "name": "scan_fix"}` → READ a capped `steps_json` string;
   copy it into `workflow`: `{"recipe": "custom", "stepsJson": "<exported>"}`
   → READ 3 staged tabs (find → read → verify), proving the handoff.
5. `{"op": "load", "name": "scan_fix"}` → READ the 3 steps; `{"op": "list"}`
   → READ the recipe summary; `{"op": "delete", "name": "scan_fix"}` → READ
   `0 recipes`.
6. `{"op": "export", "name": "missing"}` → READ clean `success=False` error;
   `{"op": "save", "name": "", "steps": [...]}` → READ empty-name error; state
   unchanged.
7. `{"list_tabs": true}` → confirm `_update_tabs` kept a single tab;
   `{"close_tab": "<id>"}` → close loop.

## Owning dept: **media**
Rationale: it is a composite-app tool in the `workflow`/`stage_digest`/`data_join`
family — it manages the recipes `workflow` executes — is stdlib-only, and needs
no new shared dependency. Queue rank: **second in the media queue** — keep
`data_join` first (the accepted data-merge step); `recipe_book` closes the
"compose from scratch every time" gap by letting agents save, audit and reuse
pipelines that hand directly to `workflow(recipe=custom)`, completing the
compose loop.
