MANIFEST = {
    "app_id": "traceback_explain",
    "name": "Traceback Explain",
    "description": (
        "Read-only traceback parser: extract exception type/message and capped "
        "ordered frames with path-guarded source lines, focus the deepest frame, "
        "and emit a ready-to-paste read_from_file params sketch. No execution."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧭",
    "parameters": [
        {"name": "text", "type": "string", "description": "Explicit traceback/error text to parse (primary offline path).", "required": False},
        {"name": "path", "type": "string", "description": "Path-guarded log file to read instead of `text`.", "required": False},
        {"name": "working_dir", "type": "string", "description": "Root for resolving relative frame paths (default cwd).", "required": False},
        {"name": "focus_index", "type": "integer", "description": "1-based frame to focus; default deepest resolvable frame.", "required": False},
        {"name": "include_source", "type": "boolean", "description": "Read each frame's source line via path_guard (default true).", "required": False, "default": True},
        {"name": "max_frames", "type": "integer", "description": "Frame cap (max 30).", "required": False, "default": 12},
        {"name": "max_source_lines", "type": "integer", "description": "Source context lines per frame (max 10).", "required": False, "default": 3},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a traceback was parsed.", "required": True},
        {"name": "exception_type", "type": "string", "description": "Exception class name (e.g. ValueError).", "required": False},
        {"name": "exception_message", "type": "string", "description": "Exception message text.", "required": False},
        {"name": "frames", "type": "list", "description": "Capped [{file, line, func, source, skipped}] rows in traceback order.", "required": True},
        {"name": "frame_count", "type": "integer", "description": "Number of frames parsed.", "required": True},
        {"name": "focus", "type": "object", "description": "Focused frame {file, line, func, source}.", "required": False},
        {"name": "read_params", "type": "object", "description": "Ready-to-paste read_from_file params for the focus frame, e.g. {\"path\": \"...\"}.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when frames or source context were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty/unparseable input or an outside-root `path`.", "required": False},
    ],
    "config_schema": [
        {"name": "max_frames", "type": "integer", "label": "Max Frames", "description": "Maximum frames kept (1-30).", "required": False, "default": 12},
        {"name": "max_source_lines", "type": "integer", "label": "Max Source Lines", "description": "Source context lines per frame (1-10).", "required": False, "default": 3},
        {"name": "max_text_chars", "type": "integer", "label": "Max Input Chars", "description": "Traceback input char cap (max 8000).", "required": False, "default": 4000},
    ],
}
