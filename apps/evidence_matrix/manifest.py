MANIFEST = {
    "app_id": "evidence_matrix",
    "name": "Evidence Matrix",
    "description": (
        "Per-agent research synthesis layer held in tab state: track questions "
        "and evidence (claim + source + stance + confidence), surface "
        "contradictions and coverage gaps, and report research readiness. "
        "No network or filesystem I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧭",
    "parameters": [
        {"name": "op", "type": "string", "description": "add_question|add_evidence|set_stance|list|matrix|clear (default matrix).", "required": False, "default": "matrix", "enum": ["add_question", "add_evidence", "set_stance", "list", "matrix", "clear"]},
        {"name": "question", "type": "string", "description": "Research question text for op=add_question.", "required": False},
        {"name": "question_index", "type": "integer", "description": "1-based question row for add_evidence/set_stance.", "required": False},
        {"name": "claim", "type": "string", "description": "Claim text for op=add_evidence.", "required": False},
        {"name": "source", "type": "string", "description": "Source ref (URL or short title) for op=add_evidence.", "required": False},
        {"name": "stance", "type": "string", "description": "supports|contradicts|neutral (default supports).", "required": False, "default": "supports", "enum": ["supports", "contradicts", "neutral"]},
        {"name": "confidence", "type": "integer", "description": "Evidence confidence 0-3 (default 1).", "required": False, "default": 1},
        {"name": "evidence_index", "type": "integer", "description": "1-based evidence row within the question for op=set_stance.", "required": False},
        {"name": "max_questions", "type": "integer", "description": "Question cap (max 20).", "required": False, "default": 8},
        {"name": "max_evidence", "type": "integer", "description": "Evidence cap per question (max 50).", "required": False, "default": 25},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op was applied.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "questions", "type": "list", "description": "Capped [{text, evidence:[...]}] rows.", "required": True},
        {"name": "question_count", "type": "integer", "description": "Number of questions.", "required": True},
        {"name": "evidence_count", "type": "integer", "description": "Total evidence rows across all questions.", "required": False},
        {"name": "conflicts", "type": "list", "description": "Claims with both supporting and contradicting evidence: [{question, claim, supports, contradicts}].", "required": False},
        {"name": "gaps", "type": "list", "description": "Question texts that have no evidence rows.", "required": False},
        {"name": "readiness", "type": "string", "description": "Compact signal: answered/total questions, conflicts=N, gaps=M.", "required": False},
        {"name": "error", "type": "string", "description": "Error on an invalid op/index/empty text.", "required": False},
    ],
    "config_schema": [
        {"name": "max_questions", "type": "integer", "label": "Max Questions", "description": "Maximum questions kept (1-20).", "required": False, "default": 8},
        {"name": "max_evidence", "type": "integer", "label": "Max Evidence", "description": "Maximum evidence rows per question (1-50).", "required": False, "default": 25},
        {"name": "max_text_chars", "type": "integer", "label": "Max Text Chars", "description": "Per question/claim/source text cap (max 500).", "required": False, "default": 200},
    ],
}
