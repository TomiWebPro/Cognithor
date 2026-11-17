from __future__ import annotations

import os
from typing import Optional

from apps._lib.path_guard import path_error_result, resolve_fs_path
from core.app.app_manager import AppHandler


def execute_write_file(file_path: str, content: str, app_config: Optional[dict] = None) -> dict:
    try:
        abs_path = resolve_fs_path(
            file_path,
            app_config=app_config,
            default="",
            expect="any",
            allow_missing_leaf=True,
        )
        if os.path.exists(abs_path) and os.path.isdir(abs_path):
            return {"success": False, "error": f"Is a directory: {abs_path}", "path": str(file_path)}
        dir_path = os.path.dirname(abs_path)
        if dir_path and not os.path.exists(dir_path):
            os.makedirs(dir_path, exist_ok=True)

        with open(abs_path, "w", encoding="utf-8") as f:
            f.write(content)

        bytes_written = len(content.encode("utf-8"))
        return {
            "success": True,
            "path": abs_path,
            "bytes_written": bytes_written,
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
    from apps._lib.interface import build_interface

    if result is None:
        result = params.get("result") or params.get("last_result")

    file_path = params.get("filePath", "")
    request_lines = [f"  Target file: {file_path}"] if file_path else []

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
        'Not executed yet. Run execute with {"filePath": "...", "content": "..."} to write.',
    )


class WriteFileHandler(AppHandler):
    def generate_interface(
        self,
        params: dict,
        tab_label: Optional[str] = None,
    ) -> str:
        return generate_write_file_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        file_path = params.get("filePath", "")
        content = params.get("content", "")
        result = execute_write_file(file_path, content, app_config=params.get("_app_config"))
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label:
            result["_update_tabs"] = [
                {
                    "app_id": "write_to_file",
                    "tab_label": tab_label,
                    "params": {"result": result},
                }
            ]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return f"Wrote {result['bytes_written']} bytes to {result['path']}"
        return result.get("past_action_summary")
