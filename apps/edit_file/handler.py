from __future__ import annotations

import os
from typing import Optional

from apps._lib.path_guard import path_error_result, resolve_fs_path
from core.app.app_manager import AppHandler


def execute_edit_file(
    file_path: str,
    old_string: str,
    new_string: str,
    replace_all: bool = False,
    app_config: Optional[dict] = None,
) -> dict:
    if file_path is None or str(file_path).strip() == "":
        return {"success": False, "error": "filePath is required"}
    if old_string is None or old_string == "":
        return {"success": False, "error": "oldString is required and must be non-empty"}
    if new_string is None:
        new_string = ""
    if old_string == new_string:
        return {"success": False, "error": "newString must differ from oldString"}

    try:
        abs_path = resolve_fs_path(
            file_path,
            app_config=app_config,
            default="",
            must_exist=True,
            expect="file",
        )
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
    }


def generate_edit_file_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    label = f" ({tab_label})" if tab_label else ""
    lines = [
        f"[edit_file]{label}",
        "  Status: Open",
        "",
    ]

    if result is None:
        result = params.get("result") or params.get("last_result")

    file_path = params.get("filePath", "")
    if file_path:
        lines.append(f"  Target file: {file_path}")

    if result and result.get("success"):
        lines.append(f"  File: {result.get('path', file_path)}")
        lines.append(f"  Replacements: {result.get('replacements', 0)}")
    elif result:
        lines.append(f"  Error: {result.get('error', 'Unknown error')}")
        if "path" in result and result.get("path"):
            lines.append(f"  File: {result['path']}")
        if "matches" in result:
            lines.append(f"  Matches: {result['matches']}")
    else:
        lines.append("  Not executed yet. Run execute with filePath, oldString, and newString to edit.")

    return "\n".join(lines)


class EditFileHandler(AppHandler):
    def generate_interface(
        self,
        params: dict,
        tab_label: Optional[str] = None,
    ) -> str:
        return generate_edit_file_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        result = execute_edit_file(
            params.get("filePath", ""),
            params.get("oldString", ""),
            params.get("newString", ""),
            replace_all=bool(params.get("replaceAll", False)),
            app_config=params.get("_app_config"),
        )
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label:
            result["_update_tabs"] = [
                {
                    "app_id": "edit_file",
                    "tab_label": tab_label,
                    "params": {"result": result},
                }
            ]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            n = result.get("replacements", 0)
            plural = "replacement" if n == 1 else "replacements"
            return f"Edited {result.get('path')} ({n} {plural})"
        return f"Edit failed: {result.get('error', 'unknown error')}"
