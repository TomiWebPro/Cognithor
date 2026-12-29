from __future__ import annotations

import os
from typing import Optional

from apps._lib.path_guard import (
    SERVICE_WRITE_DENIED,
    path_error_result,
    resolve_fs_path,
    service_path_error,
)
from apps._lib.output import truncate_text
from core.app.app_manager import AppHandler

# Issue #288: shared service-source/config deny-list (apps/_lib/path_guard.py).
# Checked after resolve_fs_path and independent of app_config, so no
# fs_allow_roots / allowed_roots value can override it.
_WRITE_DENIED = SERVICE_WRITE_DENIED
_service_path_error = service_path_error


# Hard cap on the source file we are willing to read/rewrite in one execute.
# Per-agent app config may lower it via `max_file_bytes`, never raise it.
_MAX_FILE_BYTES = 1024 * 1024


def _coerce_limit(value, default: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(1, min(n, hi))


def _requested_file_path(params: dict) -> str:
    """Accept canonical filePath plus common aliases (path, file_path, filename, file)."""
    if not isinstance(params, dict):
        return ""
    for key in ("filePath", "path", "file_path", "filename", "file"):
        val = params.get(key)
        if val not in (None, "") and str(val).strip() != "":
            return str(val)
    return ""


def _first_present_str(params: dict, keys: tuple[str, ...], default: Optional[str]) -> Optional[str]:
    """Return the first non-None value among alias keys (preserving empty string '')."""
    if not isinstance(params, dict):
        return default
    for key in keys:
        if key in params and params[key] is not None:
            return params[key]
    return default


def _first_present_bool(params: dict, keys: tuple[str, ...], default: bool = False) -> bool:
    if not isinstance(params, dict):
        return default
    for key in keys:
        if key in params and params[key] is not None:
            return bool(params[key])
    return default


def _tab_params_for_result(params: dict, result: dict) -> dict:
    """Keep the target path alongside a compact result (issue #072).

    ``oldString``/``newString`` are deliberately not persisted — they are the
    bulky part of the request and would bloat every rebuilt interface. Internal
    ``_`` keys (including the self-referential ``_update_tabs``) are dropped.
    A shared primitive in ``apps/_lib/`` is requested in
    ``proposals/_lib-requests.md``; builders may not edit ``_lib``.
    """
    stored = {k: v for k, v in result.items() if not k.startswith("_")}
    tab_params = {"result": stored}
    file_path = _requested_file_path(params)
    if file_path:
        tab_params["filePath"] = file_path
    return tab_params


def execute_edit_file(
    file_path: str,
    old_string: str,
    new_string: str,
    replace_all: bool = False,
    app_config: Optional[dict] = None,
) -> dict:
    if file_path is None or str(file_path).strip() == "":
        return {
            "success": False,
            "error": "filePath is required (path, file_path, filename, and file are accepted as aliases)",
        }
    if old_string is None or old_string == "":
        return {
            "success": False,
            "error": "oldString is required and must be non-empty (old_string, oldText, and old_text are accepted as aliases)",
        }
    # Issue #413: a missing newString must fail loudly, never delete silently.
    if new_string is None:
        return {
            "success": False,
            "error": "newString is required (new_string, newText, and new_text are accepted as aliases)",
        }
    if old_string == new_string:
        return {"success": False, "error": "newString must differ from oldString"}

    cfg = app_config if isinstance(app_config, dict) else {}
    max_file_bytes = _coerce_limit(
        cfg.get("max_file_bytes", _MAX_FILE_BYTES), _MAX_FILE_BYTES, _MAX_FILE_BYTES
    )

    try:
        abs_path = resolve_fs_path(
            file_path,
            app_config=app_config,
            default="",
            must_exist=True,
            expect="file",
        )
        service_error = _service_path_error(abs_path)
        if service_error:
            return {
                "success": False,
                "error": service_error,
                "path": abs_path,
                "requested_path": str(file_path),
                "past_action_summary": f"edit_file denied: {service_error}",
            }
        try:
            source_size = os.path.getsize(abs_path)
        except OSError:
            source_size = None  # vanished between resolve and stat; read still guarded below
        if source_size is not None and source_size > max_file_bytes:
            return {
                "success": False,
                "error": (
                    f"File too large to edit: {source_size} bytes exceeds "
                    f"the {max_file_bytes}-byte limit"
                ),
                "path": abs_path,
                "size": source_size,
                "max_bytes": max_file_bytes,
            }
        with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
    except FileNotFoundError:
        return {"success": False, "error": f"File not found: {str(file_path)}", "path": str(file_path)}
    except PermissionError as e:
        return {"success": False, "error": f"Permission denied: {e}", "path": str(file_path)}
    except IsADirectoryError:
        return {"success": False, "error": f"Is a directory: {str(file_path)}", "path": str(file_path)}
    except Exception as e:
        return path_error_result(e, file_path)

    count = content.count(old_string)
    if count == 0:
        return {
            "success": False,
            "error": "oldString not found in file",
            "path": abs_path,
            "replacements": 0,
        }
    if not replace_all and count > 1:
        return {
            "success": False,
            "error": f"oldString found {count} times; provide more context or set replaceAll to true",
            "path": abs_path,
            "matches": count,
            "replacements": 0,
        }

    if replace_all:
        new_content = content.replace(old_string, new_string)
        replacements = count
    else:
        new_content = content.replace(old_string, new_string, 1)
        replacements = 1

    # A replacement can grow the file beyond the cap even when the source was
    # under it; guard the final payload too so no oversized rewrite happens.
    new_size = len(new_content.encode("utf-8"))
    if new_size > max_file_bytes:
        return {
            "success": False,
            "error": (
                f"Edited content would exceed the {max_file_bytes}-byte limit "
                f"({new_size} bytes)"
            ),
            "path": abs_path,
            "size": new_size,
            "max_bytes": max_file_bytes,
        }

    try:
        with open(abs_path, "w", encoding="utf-8") as f:
            f.write(new_content)
    except PermissionError as e:
        return {"success": False, "error": f"Permission denied: {e}", "path": abs_path}
    except OSError as e:
        return {"success": False, "error": str(e), "path": abs_path}

    return {
        "success": True,
        "path": abs_path,
        "replacements": replacements,
        "bytes_written": new_size,
    }


def _cap_path(value) -> str:
    """Bound a model-controlled path for display (issue #321).

    One oversized ``filePath`` was re-rendered three times per turn
    (Target/Error/File lines). The full path stays in tab params for
    ``execute`` — only the display is capped.
    """
    capped, _, _ = truncate_text(str(value), max_chars=300,
                                 marker="... [truncated]")
    return capped


def _error_detail_lines(result: dict) -> list[str]:
    """Extra key/value lines for a failed edit (issue #071).

    Local stand-in for a pending generic ``apps._lib.interface`` primitive
    (compact key/value + error-detail lines). See ``proposals/_lib-requests.md``.
    """
    detail: list[str] = []
    if result.get("path"):
        detail.append(f"  File: {_cap_path(result['path'])}")
    if result.get("size") is not None:
        size_line = f"  Size: {result['size']} bytes"
        if result.get("max_bytes"):
            size_line += f" (limit {result['max_bytes']} bytes)"
        detail.append(size_line)
    if "matches" in result:
        detail.append(f"  Matches: {result['matches']}")
    return detail


def generate_edit_file_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    """Render the tab via the shared interface helper primitives (issue #071)."""
    from apps._lib.interface import (
        app_header,
        error_line,
        join_lines,
        not_executed,
        tab_result,
    )

    if result is None:
        result = tab_result(params)

    lines = [app_header("edit_file", tab_label), ""]

    # Prefer the explicit request field; fall back to the result path so tabs
    # persisted before issue #072 still render a target.
    file_path = _requested_file_path(params) or (result or {}).get("path", "")
    if file_path:
        lines.append(f"  Target file: {_cap_path(file_path)}")

    if result and result.get("success"):
        lines.append(f"  File: {_cap_path(result.get('path', file_path))}")
        lines.append(f"  Replacements: {result.get('replacements', 0)}")
    elif result:
        lines.append(error_line(result))
        lines.extend(_error_detail_lines(result))
    else:
        lines.append(
            not_executed(
                'Not executed yet. Run execute with {"filePath" (or "path" / "file_path"): "...", "oldString": "...", "newString": "..."} to edit.'
            )
        )

    return join_lines(lines)


class EditFileHandler(AppHandler):
    def generate_interface(
        self,
        params: dict,
        tab_label: Optional[str] = None,
    ) -> str:
        return generate_edit_file_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        result = execute_edit_file(
            _requested_file_path(params),
            _first_present_str(params, ("oldString", "old_string", "oldText", "old_text"), ""),
            _first_present_str(params, ("newString", "new_string", "newText", "new_text"), None),
            replace_all=_first_present_bool(params, ("replaceAll", "replace_all"), False),
            app_config=params.get("_app_config"),
        )
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label:
            result["_update_tabs"] = [
                {
                    "app_id": "edit_file",
                    "tab_label": tab_label,
                    "params": _tab_params_for_result(params, result),
                }
            ]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            n = result.get("replacements", 0)
            plural = "replacement" if n == 1 else "replacements"
            return f"Edited {result.get('path')} ({n} {plural})"
        return f"Edit failed: {result.get('error', 'unknown error')}"
