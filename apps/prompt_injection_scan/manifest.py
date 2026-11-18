MANIFEST = {
    "app_id": "prompt_injection_scan",
    "name": "Prompt Injection Scan",
    "description": (
        "Read-only ingestion safety gate for research text: scan bounded inline "
        "text or a path-guarded file for instruction phrases, role markers, "
        "embedded harness commands, exfiltration lures and obfuscation, emit "
        "capped findings with severities, a safe flag and a redacted clean_text "
        "ready to hand to claim_extract/source_notebook. No fetch, no execution, "
        "no writes, no truth judgement."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🛡️",
    "parameters": [
        {"name": "op", "type": "string", "description": "scan|clear (default scan).", "required": False, "default": "scan", "enum": ["scan", "clear"]},
        {"name": "text", "type": "string", "description": "Inline untrusted text to scan (typically html_to_text/fetch_url output). Ignored when path is set.", "required": False},
        {"name": "path", "type": "string", "description": "Path-guarded text file to scan instead of text (resolved through the shared fs path guard).", "required": False},
        {"name": "working_dir", "type": "string", "description": "Root for resolving a relative path (default cwd).", "required": False},
        {"name": "source_label", "type": "string", "description": "Short label for the scanned source (url/doc_id/tab label), echoed into findings and the handoff hint.", "required": False, "default": ""},
        {"name": "min_severity", "type": "string", "description": "Only report findings at or above this severity: low|medium|high (default low).", "required": False, "default": "low", "enum": ["low", "medium", "high"]},
        {"name": "redact", "type": "boolean", "description": "Emit clean_text with flagged spans replaced by [REDACTED:<rule>] (default true).", "required": False, "default": True},
        {"name": "max_chars", "type": "integer", "description": "Input text char cap (1-20000).", "required": False, "default": 8000},
        {"name": "max_findings", "type": "integer", "description": "Max findings rows (1-60).", "required": False, "default": 30},
        {"name": "max_line_chars", "type": "integer", "description": "Per matched/snippet char cap (1-300).", "required": False, "default": 160},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when text/path was read and a scan ran (a dirty result is a valid finding).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "source_label", "type": "string", "description": "Label echoed from input.", "required": False},
        {"name": "safe", "type": "boolean", "description": "True when no finding at or above min_severity was present.", "required": True},
        {"name": "finding_count", "type": "integer", "description": "Findings at or above min_severity.", "required": False},
        {"name": "high_count", "type": "integer", "description": "Findings at high severity.", "required": False},
        {"name": "medium_count", "type": "integer", "description": "Findings at medium severity.", "required": False},
        {"name": "low_count", "type": "integer", "description": "Findings at low severity.", "required": False},
        {"name": "findings", "type": "list", "description": "Capped [{line, rule, severity, matched, snippet}] rows in source order.", "required": False},
        {"name": "rules_fired", "type": "list", "description": "Capped distinct rule names that fired.", "required": False},
        {"name": "clean_text", "type": "string", "description": "Capped text with flagged spans redacted (empty when redact=false).", "required": False},
        {"name": "next_hint", "type": "string", "description": "Ready-to-paste claim_extract/source_notebook params using clean_text when safe after redaction, else a short quarantine hint.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when input/findings/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty input, missing/unreadable/out-of-roots path or invalid op/severity.", "required": False},
    ],
    "config_schema": [
        {"name": "fs_allow_roots", "type": "string", "label": "Allowed Roots", "description": "Roots a scanned path must stay inside (workspace + temp by default).", "required": False, "default": ""},
        {"name": "min_severity", "type": "string", "label": "Min Severity", "description": "Report findings at or above low|medium|high (default low).", "required": False, "default": "low"},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Input text char cap (1-20000).", "required": False, "default": 8000},
        {"name": "max_findings", "type": "integer", "label": "Max Findings", "description": "Max findings rows (1-60).", "required": False, "default": 30},
        {"name": "max_file_bytes", "type": "integer", "label": "Max File Bytes", "description": "Cap on bytes read from a scanned file (max 524288).", "required": False, "default": 200000},
        {"name": "redact", "type": "boolean", "label": "Redact", "description": "Emit a redacted clean_text for safe handoff.", "required": False, "default": True},
    ],
}
