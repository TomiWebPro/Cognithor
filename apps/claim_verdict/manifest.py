MANIFEST = {
    "app_id": "claim_verdict",
    "name": "Claim Verdict",
    "description": (
        "Per-agent tab-state verdict calculator: aggregate a claim's evidence "
        "(supports/contradicts/neutral + confidence) into supported/refuted/"
        "uncertain with a confidence score, rationale and ready-to-paste "
        "citations for answer_draft. No filesystem/network I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "⚖️",
    "parameters": [
        {"name": "op", "type": "string", "description": "set|evaluate|list|get|clear (default evaluate).", "required": False, "default": "evaluate", "enum": ["set", "evaluate", "list", "get", "clear"]},
        {"name": "name", "type": "string", "description": "Verdict/claim name for set/evaluate/get/clear.", "required": False},
        {"name": "claim", "type": "string", "description": "Claim text (op=set).", "required": False},
        {"name": "evidence", "type": "list", "description": "For set: [{text, source, stance, confidence}] with stance supports|contradicts|neutral and confidence 0..1.", "required": False},
        {"name": "min_evidence", "type": "integer", "description": "Min directional (support/contradict) items before a firm verdict (1-10).", "required": False, "default": 2},
        {"name": "support_threshold", "type": "float", "description": "Absolute weighted margin needed for supported/refuted (0..1).", "required": False, "default": 0.15},
        {"name": "max_evidence", "type": "integer", "description": "Max evidence items retained (max 30).", "required": False, "default": 10},
        {"name": "max_chars", "type": "integer", "description": "Per text/source char cap (max 1000).", "required": False, "default": 300},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op was applied.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "name", "type": "string", "description": "Verdict name.", "required": False},
        {"name": "verdict", "type": "string", "description": "supported | refuted | uncertain (op=evaluate).", "required": False},
        {"name": "confidence", "type": "float", "description": "Average directional evidence confidence 0..1.", "required": False},
        {"name": "rationale", "type": "string", "description": "Capped one-line rationale with counts, top support/contradict and weighted margin.", "required": False},
        {"name": "citations", "type": "list", "description": "Capped [{source, stance, confidence}] of the strongest support and contradiction.", "required": False},
        {"name": "evidence_count", "type": "integer", "description": "Number of evidence items evaluated.", "required": False},
        {"name": "ready", "type": "boolean", "description": "True when verdict != uncertain (safe to hand to answer_draft).", "required": False},
        {"name": "verdicts", "type": "list", "description": "Capped [{name, claim, verdict, confidence}] rows (op=list).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when evidence/text were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on invalid op, unknown name, bad stance/confidence or missing evidence.", "required": False},
    ],
    "config_schema": [
        {"name": "max_evidence", "type": "integer", "label": "Max Evidence", "description": "Maximum evidence items retained (1-30).", "required": False, "default": 10},
        {"name": "min_evidence", "type": "integer", "label": "Min Evidence", "description": "Min directional items for a firm verdict (1-10).", "required": False, "default": 2},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per text/source char cap (max 1000).", "required": False, "default": 300},
    ],
}
