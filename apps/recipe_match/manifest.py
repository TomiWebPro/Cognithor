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
    "author": "media",
    "icon": "🔎",
    "parameters": [
        {
            "name": "op",
            "type": "string",
            "description": "rank|clear (default rank).",
            "required": False,
            "default": "rank",
            "enum": ["rank", "clear"],
        },
        {
            "name": "goal",
            "type": "string",
            "description": "The user's goal / natural-language task to match.",
            "required": False,
        },
        {
            "name": "recipes",
            "type": "list",
            "description": (
                "List (or JSON string) of recipe descriptors "
                "{name, title?, steps?:[{app_id,tab_label?,params?}]}; the shape "
                "recipe_book.list / export emits."
            ),
            "required": False,
        },
        {
            "name": "known_apps",
            "type": "list",
            "description": "Optional app-id allowlist handed to plan_validate in validate_params.",
            "required": False,
        },
        {
            "name": "min_score",
            "type": "integer",
            "description": "Minimum 0-100 score for a recipe to appear in matches.",
            "required": False,
            "default": 1,
        },
        {
            "name": "max_recipes",
            "type": "integer",
            "description": "Max recipes consumed (1-60).",
            "required": False,
            "default": 30,
        },
        {
            "name": "max_rows",
            "type": "integer",
            "description": "Max match/gap rows (1-60).",
            "required": False,
            "default": 20,
        },
        {
            "name": "max_chars",
            "type": "integer",
            "description": "Per goal/name/reason char cap (1-500).",
            "required": False,
            "default": 240,
        },
        {
            "name": "timeout_seconds",
            "type": "integer",
            "description": "Soft wall-clock budget for ranking (hard cap 30).",
            "required": False,
            "default": 5,
        },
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
        {"name": "agent_id", "type": "string", "description": "Agent that ran the recommendation (runner-injected).", "required": False},
    ],
    "config_schema": [
        {"name": "min_score", "type": "integer", "label": "Min Score", "description": "Minimum 0-100 score to appear in matches (0-100).", "required": False, "default": 1},
        {"name": "max_recipes", "type": "integer", "label": "Max Recipes", "description": "Max recipes consumed (1-60).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per goal/name/reason cap (1-500).", "required": False, "default": 240},
    ],
}
