MANIFEST = {
    "app_id": "answer_seed",
    "name": "Answer Seed",
    "description": (
        "Deterministic read-only verdict-to-answer_draft seed adapter for the "
        "research loop: map claim_verdict rows into numbered sources and cited "
        "claims, drop refuted/uncertain/uncited rows with reasons, and emit "
        "ready-to-paste answer_draft and answer_review params. Stdlib, "
        "tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🔗",
    "parameters": [
        {"name": "op", "type": "string", "description": "build|add|list|clear (default build). build regenerates the seed from the verdict registry.", "required": False, "default": "build", "enum": ["build", "add", "list", "clear"]},
        {"name": "title", "type": "string", "description": "Answer title/question passed into the answer_draft seed.", "required": False, "default": ""},
        {"name": "verdicts_json", "type": "string", "description": "JSON list of claim_verdict-shaped rows {name, claim|text, verdict, ready?, citations:[{source, url?, title?, stance?}]} for build/add.", "required": False, "default": "[]"},
        {"name": "verdicts_state", "type": "string", "description": "Capped JSON seed/transplant of the verdict registry; wins over tab state when supplied.", "required": False},
        {"name": "include", "type": "string", "description": "supported|non_uncertain|all — which verdicts may enter the seed (default supported).", "required": False, "default": "supported", "enum": ["supported", "non_uncertain", "all"]},
        {"name": "dedupe", "type": "boolean", "description": "Collapse citation refs with the same canonical source key into one numbered source (default true).", "required": False, "default": True},
        {"name": "max_claims", "type": "integer", "description": "Max cited claims in the seed (1-50, default 20).", "required": False, "default": 20},
        {"name": "max_sources", "type": "integer", "description": "Max numbered sources in the seed (1-50, default 20).", "required": False, "default": 20},
        {"name": "max_citations", "type": "integer", "description": "Max citation refs kept per claim (1-10, default 4).", "required": False, "default": 4},
        {"name": "max_chars", "type": "integer", "description": "Per text/source/title char cap (1-1000, default 300).", "required": False, "default": 300},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a seed was built or a registry op applied (an empty seed is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "title", "type": "string", "description": "Answer title as resolved.", "required": False},
        {"name": "sources", "type": "list", "description": "Capped [{id, url, title}] rows with stable S<n> ids.", "required": False},
        {"name": "claims", "type": "list", "description": "Capped [{text, source_ids:[S<n>,...]}] rows for included claims.", "required": False},
        {"name": "seed_params", "type": "dict", "description": "Ready-to-paste answer_draft params {op:'init', title, sources, claims}.", "required": False},
        {"name": "review_params", "type": "dict", "description": "Ready-to-paste answer_review params {op:'review', draft:[{text,citations:[int]}], sources:[url]} for the same seed.", "required": False},
        {"name": "included_count", "type": "integer", "description": "Claims that entered the seed.", "required": False},
        {"name": "dropped", "type": "list", "description": "Capped [{name, reason}] rows; reason in refuted|uncertain|no_citation|unknown_verdict.", "required": False},
        {"name": "unresolved", "type": "list", "description": "Capped citation refs that could not yield a source key (char-capped).", "required": False},
        {"name": "source_count", "type": "integer", "description": "Numbered sources emitted.", "required": False},
        {"name": "coverage", "type": "string", "description": "Compact cited/total signal, e.g. 'cited=3 total=3'.", "required": False},
        {"name": "ready", "type": "boolean", "description": "True when every included claim has >=1 resolved citation and no uncertain/refuted claim was forced in by include=all.", "required": False},
        {"name": "verdicts", "type": "list", "description": "Capped [{name, verdict, citations}] rows for op=list.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when claims/sources/citations/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, non-list input, unknown op/include or a bad cap.", "required": False},
    ],
    "config_schema": [
        {"name": "include", "type": "string", "label": "Include", "description": "supported|non_uncertain|all (default supported).", "required": False, "default": "supported"},
        {"name": "dedupe", "type": "boolean", "label": "Dedupe Sources", "description": "Collapse identical canonical source keys (default true).", "required": False, "default": True},
        {"name": "max_claims", "type": "integer", "label": "Max Claims", "description": "Maximum cited claims (1-50).", "required": False, "default": 20},
        {"name": "max_sources", "type": "integer", "label": "Max Sources", "description": "Maximum numbered sources (1-50).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per text/source char cap (1-1000).", "required": False, "default": 300},
    ],
}
