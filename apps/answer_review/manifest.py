MANIFEST = {
    "app_id": "answer_review",
    "name": "Answer Review",
    "description": (
        "Read-only delivery gate for a cited answer draft: flag uncited/dangling "
        "citations and refuted-or-uncertain claims presented as fact, check goal "
        "coverage, and emit a ready flag, capped issues and a ready-to-paste "
        "answer_draft fix sketch. No network/filesystem I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🛡️",
    "parameters": [
        {"name": "op", "type": "string", "description": "review|set_draft|set_verdicts|set_sources|set_goals|clear (default review).", "required": False, "default": "review", "enum": ["review", "set_draft", "set_verdicts", "set_sources", "set_goals", "clear"]},
        {"name": "draft", "type": "list", "description": "Claims [{text, citations:[int]}] from answer_draft; a JSON string is also accepted.", "required": False},
        {"name": "verdicts", "type": "list", "description": "Optional [{name/text, verdict: supported|refuted|uncertain, confidence}] from claim_verdict.", "required": False},
        {"name": "sources", "type": "list", "description": "Optional numbered source list; citation ints must resolve to 1..len(sources).", "required": False},
        {"name": "goals", "type": "list", "description": "Optional sub-question strings from query_planner to check coverage against.", "required": False},
        {"name": "allow_uncertain", "type": "boolean", "description": "Treat uncertain-as-fact as a warning instead of an error (default false).", "required": False, "default": False},
        {"name": "require_citations", "type": "boolean", "description": "Every claim must carry at least one resolvable citation (default true).", "required": False, "default": True},
        {"name": "max_claims", "type": "integer", "description": "Max claims reviewed (1-50).", "required": False, "default": 20},
        {"name": "max_issues", "type": "integer", "description": "Max issue rows retained (1-50).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per text/source char cap (max 2000).", "required": False, "default": 600},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a reviewable draft was parsed and reviewed.", "required": True},
        {"name": "ready", "type": "boolean", "description": "True when no error-severity issues were found (safe to deliver).", "required": True},
        {"name": "issues", "type": "list", "description": "Capped [{claim_index, severity, code, detail}] rows.", "required": False},
        {"name": "issue_count", "type": "integer", "description": "Number of issue rows retained.", "required": False},
        {"name": "claim_count", "type": "integer", "description": "Number of claims reviewed.", "required": False},
        {"name": "cited_count", "type": "integer", "description": "Claims with at least one resolvable citation.", "required": False},
        {"name": "dangling_citations", "type": "integer", "description": "Count of [n] markers that do not resolve to a registered source.", "required": False},
        {"name": "uncovered_goals", "type": "list", "description": "Capped goal strings not present in the draft text.", "required": False},
        {"name": "summary", "type": "string", "description": "Compact tab-readable review summary (capped).", "required": False},
        {"name": "fix_params", "type": "string", "description": "Capped JSON {claims, sources} sketch with refuted/uncertain claims dropped, ready to paste into answer_draft.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when claims/issues/text were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty/malformed/non-list draft or invalid op.", "required": False},
    ],
    "config_schema": [
        {"name": "max_claims", "type": "integer", "label": "Max Claims", "description": "Maximum claims reviewed (1-50).", "required": False, "default": 20},
        {"name": "max_issues", "type": "integer", "label": "Max Issues", "description": "Maximum issue rows retained (1-50).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per text/source char cap (max 2000).", "required": False, "default": 600},
    ],
}
