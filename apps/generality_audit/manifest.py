MANIFEST = {
    "app_id": "generality_audit",
    "name": "Generality Audit",
    "description": (
        "Deterministic offline claim-scope integrity gate for the research loop: "
        "register evidence passages and claims, detect universal quantifiers in "
        "claims that rest on sample/locality-scoped evidence, classify "
        "scoped/overgeneralized/unknown, emit capped rows with rewrite hints, "
        "counts, a dirty flag and a ready-to-paste answer_draft fix sketch. "
        "No fetch, no rewriting of stored sources, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "⚖️",
    "parameters": [
        {"name": "op", "type": "string", "description": "audit|set_evidence|set_claims|clear (default audit).", "required": False, "default": "audit", "enum": ["audit", "set_evidence", "set_claims", "clear"]},
        {"name": "evidence", "type": "list", "description": "For set_evidence or inline audit: [{id, text, population?}] passages from evidence_passage/grounding_check. A JSON string is also accepted.", "required": False},
        {"name": "claims", "type": "list", "description": "For set_claims or inline audit: [{id?, text, evidence:[id]}] from claim_extract/answer_draft. A JSON string is also accepted.", "required": False},
        {"name": "scope_mode", "type": "string", "description": "strict flags any universal cue with any evidence scope cue; balanced (default) also needs a sample/locality cue; loose flags only explicit sample-size cues.", "required": False, "default": "balanced", "enum": ["strict", "balanced", "loose"]},
        {"name": "max_claims", "type": "integer", "description": "Max claims consumed (1-40).", "required": False, "default": 20},
        {"name": "max_evidence", "type": "integer", "description": "Max evidence rows consumed (1-80).", "required": False, "default": 40},
        {"name": "max_rows", "type": "integer", "description": "Max row outputs (1-40).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per text/cue/rewrite/sketch char cap (1-500).", "required": False, "default": 240},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when evidence+claims parsed and an audit ran (a dirty result is a valid finding).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "dirty", "type": "boolean", "description": "True when any audited claim is overgeneralized.", "required": True},
        {"name": "claim_count", "type": "integer", "description": "Claims audited.", "required": False},
        {"name": "evidence_count", "type": "integer", "description": "Evidence rows in scope.", "required": False},
        {"name": "cued_count", "type": "integer", "description": "Claims carrying at least one recognized quantifier.", "required": False},
        {"name": "scoped_count", "type": "integer", "description": "Claims whose quantifier is consistent with their evidence.", "required": False},
        {"name": "overgeneralized_count", "type": "integer", "description": "Universal claims that lean on scoped evidence.", "required": False},
        {"name": "unknown_count", "type": "integer", "description": "Claims with no quantifier or no scope signal either way.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{id, claim, quantifier, scope_cues, verdict, reason, rewrite}] rows.", "required": False},
        {"name": "rewrite_params", "type": "string", "description": "Capped ready-to-paste answer_draft params carrying the rewritten claim texts when dirty, else empty.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when claims/evidence/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on malformed JSON, empty lists, invalid op/scope_mode or bad evidence ids.", "required": False},
    ],
    "config_schema": [
        {"name": "scope_mode", "type": "string", "label": "Scope Mode", "description": "strict|balanced|loose overgeneralization sensitivity.", "required": False, "default": "balanced"},
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Maximum row outputs (1-40).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per text/cue/rewrite char cap (1-500).", "required": False, "default": 240},
    ],
}
