MANIFEST = {
    "app_id": "answer_outline",
    "name": "Answer Outline",
    "description": (
        "Per-agent tab-state answer structure ledger: define sections for a "
        "multi-part question, assign claim ids to sections, render a capped "
        "outline with coverage gaps and ready-to-paste answer_draft params. "
        "No filesystem/network I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🗂️",
    "parameters": [
        {"name": "op", "type": "string", "description": "init|add_section|assign|unassign|drop|render|list|clear (default render).", "required": False, "default": "render", "enum": ["init", "add_section", "assign", "unassign", "drop", "render", "list", "clear"]},
        {"name": "title", "type": "string", "description": "Answer title (op=init).", "required": False, "default": ""},
        {"name": "question", "type": "string", "description": "The user's multi-part question (op=init).", "required": False, "default": ""},
        {"name": "sections", "type": "list", "description": "Seed [{id,title,question?}] list (op=init).", "required": False},
        {"name": "claims", "type": "list", "description": "Seed [{id,text,source_ids?}] claim rows (op=init); answer_seed shape.", "required": False},
        {"name": "section_id", "type": "string", "description": "Section id for add_section/assign/unassign/drop.", "required": False, "default": ""},
        {"name": "section_title", "type": "string", "description": "Section heading for add_section.", "required": False, "default": ""},
        {"name": "section_question", "type": "string", "description": "Sub-question this section must answer (op=add_section).", "required": False, "default": ""},
        {"name": "claim_id", "type": "string", "description": "Claim id to assign/unassign to a section.", "required": False, "default": ""},
        {"name": "outline_state", "type": "string", "description": "Capped JSON seed/transplant of this app's own tab state; wins over tab state when supplied.", "required": False},
        {"name": "max_sections", "type": "integer", "description": "Maximum sections kept (1-12, default 6).", "required": False, "default": 6},
        {"name": "max_claims", "type": "integer", "description": "Maximum claim rows kept (1-40, default 20).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per title/question/claim char cap (1-500, default 300).", "required": False, "default": 300},
        {"name": "agent_id", "type": "string", "description": "Agent whose tabs may be read for an optional live seed.", "required": False},
        {"name": "tab_label", "type": "string", "description": "Open tab label for the optional live seed path.", "required": False},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op was applied (an empty outline is valid).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "title", "type": "string", "description": "Current answer title.", "required": False},
        {"name": "question", "type": "string", "description": "Current question.", "required": False},
        {"name": "section_count", "type": "integer", "description": "Number of sections.", "required": False},
        {"name": "claim_count", "type": "integer", "description": "Number of known claim rows.", "required": False},
        {"name": "assigned_count", "type": "integer", "description": "Claims placed in a section.", "required": False},
        {"name": "sections", "type": "list", "description": "Capped [{id,title,question,claim_ids,citation_count}] rows (render/list).", "required": False},
        {"name": "gaps", "type": "list", "description": "Capped [{kind,id,reason}] rows: empty section or unassigned claim.", "required": False},
        {"name": "coverage_pct", "type": "integer", "description": "Rounded percent of sections with at least one claim (0 when none).", "required": False},
        {"name": "outline", "type": "string", "description": "Capped human-readable outline with per-section counts (render).", "required": False},
        {"name": "draft_params", "type": "string", "description": "Capped JSON array of ready-to-paste answer_draft {op,title,sources,claims} sketches, one per section (render).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when sections/claims/text were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on invalid op, empty id/title, duplicate id or unknown section/claim.", "required": False},
    ],
    "config_schema": [
        {"name": "max_sections", "type": "integer", "label": "Max Sections", "description": "Maximum sections kept (1-12).", "required": False, "default": 6},
        {"name": "max_claims", "type": "integer", "label": "Max Claims", "description": "Maximum claim rows kept (1-40).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Field Chars", "description": "Per title/question/claim char cap (1-500).", "required": False, "default": 300},
    ],
}
