MANIFEST = {
    "app_id": "evidence_sufficiency",
    "name": "Evidence Sufficiency",
    "description": (
        "Research-loop stop/go gate: set a question sub-question spec and assess "
        "a capped claim/evidence set into per-sub-question coverage, a weighted "
        "score, a sufficient flag, the weakest sub-question and gaps, plus a "
        "ready-to-paste query_planner.add / web_search hint when more research "
        "is needed or an answer_seed.init hint when it is not. Stdlib, "
        "tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "⚖️",
    "parameters": [
        {"name": "op", "type": "string", "description": "set|assess|list|clear (default assess). set stores the question spec; assess scores claims against it.", "required": False, "default": "assess", "enum": ["set", "assess", "list", "clear"]},
        {"name": "name", "type": "string", "description": "Question spec name for set/list; default 'default'.", "required": False, "default": "default"},
        {"name": "question", "type": "string", "description": "Question text for op=set (question_intake shape or free text).", "required": False},
        {"name": "subquestions_json", "type": "string", "description": "JSON list of {id,text,weight?} sub-questions for op=set (question_intake shape).", "required": False, "default": "[]"},
        {"name": "claims_json", "type": "string", "description": "JSON list of {id,text,subquestion?,verdict?,confidence?,evidence:[{source,stance?}]} (claim_verdict/claim_cluster/evidence_matrix shape) for op=assess.", "required": False, "default": "[]"},
        {"name": "threshold", "type": "string", "description": "Overall score needed for sufficient (0-1, default 0.7). String: validated in handler.", "required": False, "default": "0.7"},
        {"name": "min_sources", "type": "integer", "description": "Distinct sources a sub-question needs to count as covered (1-10, default 2).", "required": False, "default": 2},
        {"name": "require_supported", "type": "boolean", "description": "When true, a claim only contributes coverage if verdict is supported/supported_with_caveats (default true).", "required": False, "default": True},
        {"name": "max_subquestions", "type": "integer", "description": "Max sub-questions stored/assessed (1-20, default 8).", "required": False, "default": 8},
        {"name": "max_claims", "type": "integer", "description": "Max claims assessed (1-200, default 80).", "required": False, "default": 80},
        {"name": "max_gaps", "type": "integer", "description": "Max gap rows emitted (1-30, default 12).", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "description": "Per text/reason/hint char cap (1-500, default 240).", "required": False, "default": 240},
        {"name": "sufficiency_state", "type": "string", "description": "Capped JSON seed/transplant of this app's own tab state; wins over tab state when supplied.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent whose tabs may be read for an optional live seed (injected by the harness).", "required": False},
        {"name": "tab_label", "type": "string", "description": "Open tab label for the optional live seed path.", "required": False},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op completed (insufficient is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "name", "type": "string", "description": "Question spec used/affected.", "required": False},
        {"name": "coverage", "type": "list", "description": "Capped [{id,text,claims,sources,supported,verdicts,covered,status,score,reason}] rows in sub-question order.", "required": False},
        {"name": "score", "type": "float", "description": "Weighted mean coverage score (0-1).", "required": False},
        {"name": "sufficient", "type": "boolean", "description": "True when score >= threshold and no sub-question is uncovered.", "required": True},
        {"name": "weakest", "type": "object", "description": "Lowest-scoring {id,text,score,reason} sub-question, or null when all covered.", "required": False},
        {"name": "gaps", "type": "list", "description": "Capped [{subquestion,reason,hint}] rows for uncovered/weak sub-questions.", "required": False},
        {"name": "counts", "type": "object", "description": "{subquestions,covered,weak,uncovered,claims,sources} counts.", "required": False},
        {"name": "next_action", "type": "string", "description": "Ready-to-paste query_planner.add / web_search params when insufficient, answer_seed.init params when sufficient.", "required": False},
        {"name": "draft_hint", "type": "string", "description": "Ready-to-paste answer_seed.add_claim params for the best-supported claim (empty when insufficient).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when sub-questions/claims/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, empty question/subquestions, bad op/threshold/caps.", "required": False},
    ],
    "config_schema": [
        {"name": "threshold", "type": "string", "label": "Sufficiency Threshold", "description": "Score needed for sufficient (0-1, default 0.7).", "required": False, "default": "0.7"},
        {"name": "min_sources", "type": "integer", "label": "Min Sources", "description": "Distinct sources per sub-question to count as covered (1-10).", "required": False, "default": 2},
        {"name": "max_gaps", "type": "integer", "label": "Max Gaps", "description": "Max gap rows emitted (1-30).", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per reason/hint char cap (1-500).", "required": False, "default": 240},
    ],
}
