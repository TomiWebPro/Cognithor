from __future__ import annotations

import os
from typing import Optional

from apps._lib.path_guard import (
    SERVICE_WRITE_DENIED,
    path_error_result,
    resolve_fs_path,
    service_path_error,
)
from core.app.app_manager import AppHandler

# Issue #288: shared service-source/config deny-list (apps/_lib/path_guard.py).
# Checked after resolve_fs_path and independent of app_config, so no
# fs_allow_roots/allowed_roots value can override it.
_WRITE_DENIED = SERVICE_WRITE_DENIED
_service_path_error = service_path_error


# Hard cap on the payload we are willing to write in one execute. Per-agent
# app config may lower it via `max_file_bytes`, never raise it.
_MAX_FILE_BYTES = 1024 * 1024


def _coerce_limit(value, default: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(1, min(n, hi))


def _requested_file_path(params: dict) -> str:
    """The file the model asked for, under any accepted key.

    The file apps historically required ``filePath`` while sibling apps
    (``list_directory``, ``code_grep``, ...) take ``path``.  A model that
    generalizes the sibling schema had its correct path silently dropped and
    the write landed on the process cwd (E4d/read_from_file: 102/102 failed
    executes carried the right absolute path under ``path``).  Accept the
    common aliases; callers must still reject a missing path instead of running on "".
    """
    for key in ("filePath", "path", "file_path", "filename", "file"):
        value = params.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _tab_params_for_result(params: dict, result: dict) -> dict:
    """Keep the request context alongside a compact result (issue #072).

    Only the target path is carried over from the request — never the file
    body, which can be up to 1 MiB and would bloat every rebuilt interface.
    Internal ``_`` keys (including the self-referential ``_update_tabs``) are
    dropped from the persisted copy. A shared primitive in ``apps/_lib/`` is
    requested in ``proposals/_lib-requests.md``; builders may not edit ``_lib``.
    """
    stored = {k: v for k, v in result.items() if not k.startswith("_")}
    tab_params = {"result": stored}
    file_path = _requested_file_path(params)
    if file_path not in (None, ""):
        tab_params["filePath"] = file_path
    return tab_params


def execute_write_file(
    file_path: str,
    content: str,
    app_config: Optional[dict] = None,
    append: bool = False,
) -> dict:
    cfg = app_config if isinstance(app_config, dict) else {}
    if file_path in (None, ""):
        # E4d: an absent path used to resolve to the process cwd and surface
        # "Is a directory: <cwd>", a misleading error the model then looped
        # on.  Say what is actually missing instead.
        return {
            "success": False,
            "error": "missing required parameter: filePath (path is accepted as an alias)",
            "path": "",
            "past_action_summary": "write_to_file denied: filePath is required",
        }
    max_file_bytes = _coerce_limit(
        cfg.get("max_file_bytes", _MAX_FILE_BYTES), _MAX_FILE_BYTES, _MAX_FILE_BYTES
    )
    if not isinstance(content, str):
        return {"success": False, "error": "content must be a string", "path": str(file_path)}
    content_bytes = len(content.encode("utf-8"))
    if content_bytes > max_file_bytes:
        return {
            "success": False,
            "error": (
                f"Content too large to write: {content_bytes} bytes exceeds "
                f"the {max_file_bytes}-byte limit"
            ),
            "path": str(file_path),
            "size": content_bytes,
            "max_bytes": max_file_bytes,
        }

    try:
        abs_path = resolve_fs_path(
            file_path,
            app_config=app_config,
            default="",
            expect="any",
            allow_missing_leaf=True,
        )
        service_error = _service_path_error(abs_path)
        if service_error:
            return {
                "success": False,
                "error": service_error,
                "path": abs_path,
                "requested_path": str(file_path),
                "past_action_summary": f"write_to_file denied: {service_error}",
            }
        if os.path.exists(abs_path) and os.path.isdir(abs_path):
            return {"success": False, "error": f"Is a directory: {abs_path}", "path": str(file_path)}
        dir_path = os.path.dirname(abs_path)
        if dir_path and not os.path.exists(dir_path):
            os.makedirs(dir_path, exist_ok=True)

        mode = "a" if append else "w"
        with open(abs_path, mode, encoding="utf-8") as f:
            f.write(content)

        bytes_written = content_bytes
        return {
            "success": True,
            "path": abs_path,
            "bytes_written": bytes_written,
            "mode": "append" if append else "overwrite",
        }
    except PermissionError as e:
        return {"success": False, "error": f"Permission denied: {e}", "path": str(file_path)}
    except IsADirectoryError as e:
        return {"success": False, "error": f"Is a directory: {e}", "path": str(file_path)}
    except Exception as e:
        return path_error_result(e, file_path)


def generate_write_file_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    from apps._lib.interface import build_interface, tab_result

    if result is None:
        result = tab_result(params)

    # Prefer the explicit request field; fall back to the result path so tabs
    # persisted before issue #072 still render a target (issue #072).
    file_path = _requested_file_path(params) or (result or {}).get("path", "")
    # Issue #473: cap the display; execute keeps the full value.
    from apps._lib.output import truncate_text as _truncate_text
    request_lines = [f"  Target file: {_truncate_text(str(file_path), max_chars=200, marker='...')[0]}"] if file_path else []

    def success_lines(res: dict):
        return [
            f"  Written to: {res.get('path', file_path)}",
            f"  Bytes written: {res.get('bytes_written', 0)}",
        ]

    return build_interface(
        "write_to_file",
        tab_label,
        request_lines,
        result,
        success_lines,
        "Not executed yet. Supported modes:\n"
        '    1) Create / overwrite: {"filePath" (or "path"): "...", "content": "..."}\n'
        '    2) Append to end:      {"filePath": "...", "content": "...", "append": true}\n'
        "    Tip: For multi-edit or replacing specific lines, open and use edit_file.",
    )


class WriteFileHandler(AppHandler):
    def generate_interface(
        self,
        params: dict,
        tab_label: Optional[str] = None,
    ) -> str:
        return generate_write_file_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        file_path = _requested_file_path(params)
        # Issue #447: absent/None content must fail, never silently truncate.
        # An explicit "" remains a legitimate empty-file write.
        if params.get("content") is None:
            return {"success": False, "error": "content is required",
                    "path": str(file_path),
                    "past_action_summary": "write_to_file denied: content is required"}
        content = params.get("content")
        append = bool(params.get("append", False))
        result = execute_write_file(file_path, content, app_config=params.get("_app_config"), append=append)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label:
            result["_update_tabs"] = [
                {
                    "app_id": "write_to_file",
                    "tab_label": tab_label,
                    "params": _tab_params_for_result(params, result),
                }
            ]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return f"Wrote {result['bytes_written']} bytes to {result['path']}"
        # Issue #578: every failure needs a cause line, not just the #231
        # service-path denial that sets past_action_summary. Mirror the
        # edit_file "failed: <error>" shape, bounded.
        summary = result.get("past_action_summary")
        if summary:
            return summary
        err = result.get("error")
        if err:
            text = f"Write failed: {err}"
            return text if len(text) <= 300 else text[:297] + "..."
        return None
