MANIFEST = {
    "app_id": "html_to_text",
    "name": "HTML to Text",
    "description": (
        "Strip HTML into clean readable text + a deduplicated list of absolute "
        "outbound links, for research loops. Pure, offline, deterministic: no "
        "network/filesystem I/O, no secrets. Scripts/styles/nav chrome are removed, "
        "entities decoded, whitespace normalized; only http(s) link destinations "
        "are emitted. Input and all outputs are capped."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "📄",
    "parameters": [
        {
            "name": "html",
            "type": "string",
            "description": "Raw HTML input (e.g. fetch_url 'body').",
            "required": False,
        },
        {
            "name": "source_url",
            "type": "string",
            "description": "Base URL used to absolutize relative links.",
            "required": False,
            "default": "",
        },
        {
            "name": "max_chars",
            "type": "integer",
            "description": "Text character cap (max 20000).",
            "required": False,
            "default": 6000,
        },
        {
            "name": "max_links",
            "type": "integer",
            "description": "Outbound link cap (max 200).",
            "required": False,
            "default": 40,
        },
        {
            "name": "include_links",
            "type": "boolean",
            "description": "Emit the link list.",
            "required": False,
            "default": True,
        },
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when HTML was parsed.", "required": True},
        {"name": "title", "type": "string", "description": "Page <title> text.", "required": False},
        {"name": "text", "type": "string", "description": "Clean truncated readable text.", "required": False},
        {"name": "char_count", "type": "integer", "description": "Characters of text before truncation.", "required": False},
        {"name": "links", "type": "list", "description": "Deduped [{text, url}] outbound links.", "required": False},
        {"name": "link_count", "type": "integer", "description": "Number of links before cap.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "Whether text or links were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error when no HTML supplied.", "required": False},
    ],
    "config_schema": [
        {"name": "max_chars", "type": "integer", "label": "Max Chars",
         "description": "Default output text cap (1-20000). A per-call max_chars wins.",
         "required": False, "default": 6000},
        {"name": "max_links", "type": "integer", "label": "Max Links",
         "description": "Default link cap (0-200). A per-call max_links wins.",
         "required": False, "default": 40},
        {"name": "source_url", "type": "string", "label": "Source URL",
         "description": "Optional base URL used to resolve relative links when the call omits source_url.",
         "required": False, "default": ""},
    ],
}
