from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from apps._lib.path_guard import path_error_result, resolve_fs_path
from core.app.app_manager import AppHandler

# Issue #231: local stand-in for the gate-owned apps/_lib/path_guard.py
# service-path deny-list (sqlite_query/read_from_file carry the read-side copy).
# Checked after resolve_fs_path and independent of app_config, so no
# fs_allow_roots/allowed_roots value can override it. Marked for mechanical
# replacement by gate's shared helper.
_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_DENIED_DIRS = ("data", ".git")
_DENIED_FILE_NAMES = frozenset({
    "endpoint_config.json", "cognithor.db", "cognithor_logs.db",
    ".env", ".git-credentials", ".netrc", "id_rsa", "id_ed25519",
})
_DENIED_SUFFIXES = (".pem", ".key", ".p12", ".pfx")
_WRITE_DENIED = "Service configuration paths are not writable by apps (issue #231)"


def _service_path_error(resolved: str) -> Optional[str]:
    """Return an observable policy error for service-owned paths (issue #231)."""
    try:
        path = Path(os.path.realpath(resolved))
        for name in _DENIED_DIRS:
            denied_dir = (_PROJECT_ROOT / name).resolve()
            if path == denied_dir or denied_dir in path.parents:
                return _WRITE_DENIED
        lc_name = path.name.lower()
        if lc_name in _DENIED_FILE_NAMES or lc_name.endswith(_DENIED_SUFFIXES):
            return _WRITE_DENIED
    except Exception:
        return None
    return None


# Hard cap on the payload we are willing to write in one execute. Per-agent
# app config may lower it via `max_file_bytes`, never raise it.
_MAX_FILE_BYTES = 1024 * 1024


def _coerce_limit(value, default: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(1, min(n, hi))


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
    file_path = params.get("filePath")
    if file_path not in (None, ""):
        tab_params["filePath"] = file_path
    return tab_params


def execute_write_file(file_path: str, content: str, app_config: Optional[dict] = None) -> dict:
    cfg = app_config if isinstance(app_config, dict) else {}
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

        with open(abs_path, "w", encoding="utf-8") as f:
            f.write(content)

        bytes_written = content_bytes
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

    # Prefer the explicit request field; fall back to the result path so tabs
    # persisted before issue #072 still render a target (issue #072).
    file_path = params.get("filePath") or (result or {}).get("path", "")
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
                    "params": _tab_params_for_result(params, result),
                }
            ]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return f"Wrote {result['bytes_written']} bytes to {result['path']}"
        return result.get("past_action_summary")
