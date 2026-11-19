MANIFEST = {
    "app_id": "csv_table",
    "name": "CSV Table",
    "description": (
        "Preview a local CSV as a compact, tab-readable table with an optional "
        "column filter (contains/equals/regex). Header automatically detected; "
        "delimiter auto-sniffed. Rows, cells, characters and scan time are all "
        "capped so large files stay small in the agent's context. Regex filters are ReDoS-guarded "
        "(pattern capped, catastrophic nested-quantifier shapes rejected, soft deadline checked per row)."
    ),
    "version": "1.0.1",
    "author": "system",
    "icon": "📊",
    "parameters": [
        {
            "name": "filePath",
            "type": "string",
            "description": "Path to the local CSV file (must be inside an allowed root)",
            "required": True,
        },
        {
            "name": "head",
            "type": "integer",
            "description": "Maximum matching rows to return (hard cap 100)",
            "required": False,
            "default": 10,
        },
        {
            "name": "filterColumn",
            "type": "string",
            "description": "Column name or 0-based index to filter on (empty = no filter)",
            "required": False,
            "default": "",
        },
        {
            "name": "filterValue",
            "type": "string",
            "description": "Value to match in filterColumn",
            "required": False,
            "default": "",
        },
        {
            "name": "filterMode",
            "type": "string",
            "description": "How to match filterValue",
            "required": False,
            "default": "contains",
            "enum": ["contains", "equals", "regex"],
        },
        {
            "name": "delimiter",
            "type": "string",
            "description": "Field delimiter (empty = auto-detect)",
            "required": False,
            "default": "",
        },
        {
            "name": "hasHeader",
            "type": "boolean",
            "description": "Treat the first row as column names",
            "required": False,
            "default": True,
        },
        {
            "name": "maxChars",
            "type": "integer",
            "description": "Max preview characters to return (hard cap 40000)",
            "required": False,
            "default": 8000,
        },
        {
            "name": "maxScanRows",
            "type": "integer",
            "description": "Max data rows to scan (hard cap 50000)",
            "required": False,
            "default": 5000,
        },
        {
            "name": "timeout_seconds",
            "type": "integer",
            "description": "Soft wall-clock budget for scanning in seconds (hard cap 60)",
            "required": False,
            "default": 10,
        },
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the CSV was read", "required": True},
        {"name": "path", "type": "string", "description": "Resolved absolute CSV path", "required": False},
        {"name": "columns", "type": "array", "description": "Column names (empty when hasHeader is false)", "required": False},
        {"name": "rows", "type": "array", "description": "Preview rows as lists of strings", "required": False},
        {"name": "row_count", "type": "integer", "description": "Total data rows scanned", "required": False},
        {"name": "matched_count", "type": "integer", "description": "Rows matching the filter", "required": False},
        {"name": "returned_count", "type": "integer", "description": "Rows returned in the preview", "required": False},
        {"name": "delimiter", "type": "string", "description": "Delimiter used", "required": False},
        {"name": "truncated", "type": "boolean", "description": "Whether output/scan was truncated", "required": False},
        {"name": "error", "type": "string", "description": "Error message when reading failed", "required": False},
    ],
    "config_schema": [
        {
            "name": "fs_allow_roots",
            "type": "string",
            "label": "Allowed FS Roots",
            "description": "Comma-separated extra directories csv_table may read (default: workspace + temp).",
            "required": False,
            "default": "",
        },
    ],
}
