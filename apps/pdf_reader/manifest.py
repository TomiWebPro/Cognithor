MANIFEST = {
    "app_id": "pdf_reader",
    "name": "PDF Reader",
    "description": (
        "Extract page text from a local PDF file into a compact, tab-readable "
        "preview. One page by default (or all pages, capped). Encrypted files "
        "need a password. Output is capped (pages/chars/seconds) and sanitised "
        "to plain text."
    ),
    "version": "1.0.0",
    "author": "system",
    "icon": "📄",
    "parameters": [
        {
            "name": "filePath",
            "type": "string",
            "description": "Path to the local PDF file (must be inside an allowed root)",
            "required": True,
        },
        {
            "name": "page",
            "type": "integer",
            "description": "1-based page number to extract (clamped to the document); ignored when extractAll is true",
            "required": False,
            "default": 1,
        },
        {
            "name": "extractAll",
            "type": "boolean",
            "description": "Extract up to maxPages pages starting from the requested page",
            "required": False,
            "default": False,
        },
        {
            "name": "maxPages",
            "type": "integer",
            "description": "Max pages to extract when extractAll is true (hard cap 50)",
            "required": False,
            "default": 5,
        },
        {
            "name": "maxChars",
            "type": "integer",
            "description": "Max text characters to return (hard cap 40000)",
            "required": False,
            "default": 12000,
        },
        {
            "name": "password",
            "type": "string",
            "description": "Password for encrypted PDFs",
            "required": False,
            "default": "",
        },
        {
            "name": "timeout_seconds",
            "type": "integer",
            "description": "Soft wall-clock budget for extraction in seconds (hard cap 60)",
            "required": False,
            "default": 10,
        },
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when text was extracted", "required": True},
        {"name": "path", "type": "string", "description": "Resolved absolute PDF path", "required": False},
        {"name": "page_count", "type": "integer", "description": "Total number of pages in the PDF", "required": False},
        {"name": "page", "type": "integer", "description": "Page number extracted (single-page mode)", "required": False},
        {"name": "pages", "type": "array", "description": "List of {page, text} extracted in extractAll mode", "required": False},
        {"name": "text", "type": "string", "description": "Extracted text (sanitised, capped)", "required": False},
        {"name": "chars", "type": "integer", "description": "Characters of text returned", "required": False},
        {"name": "truncated", "type": "boolean", "description": "Whether output was truncated", "required": False},
        {"name": "encrypted", "type": "boolean", "description": "Whether the PDF was encrypted", "required": False},
        {"name": "error", "type": "string", "description": "Error message when extraction failed", "required": False},
    ],
    "config_schema": [
        {
            "name": "fs_allow_roots",
            "type": "string",
            "label": "Allowed FS Roots",
            "description": "Comma-separated extra directories pdf_reader may read (default: workspace + temp).",
            "required": False,
            "default": "",
        },
    ],
}
