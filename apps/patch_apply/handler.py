"""Apply a reviewed unified diff back to path-guarded working-dir files.

Parse -> resolve paths through the shared guard -> match hunk context -> either
preview (dry-run, the default) or write behind an explicit confirm gate. Bounded
(files/hunks/bytes) and atomic (no writes if any hunk/path fails). stdlib +
apps._lib only; no shell, network or code execution.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Optional

from apps._lib.interface import build_interface, join_lines
from apps._lib.path_guard import resolve_fs_path
from core.app.app_manager import AppHandler

# Issue #231: local stand-in for the gate-owned apps/_lib/path_guard.py
# service-path deny-list (write_to_file/edit_file carry the same copy). Checked
# after resolve_fs_path and independent of app_config, so no fs_allow_roots /
# allowed_roots value can override it. Marked for mechanical replacement by
# gate's shared helper.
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

_APP_ID = "patch_apply"
_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_MAX_FILES_CAP = 20
_MAX_HUNKS_CAP = 100
_MAX_FILE_BYTES_CAP = 512_000
_INTERFACE_LINES = 50
_VERIFY_HINT = "Re-run text_diff on the same inputs to verify the applied changes."


def _coerce_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


# Issue #191: bool() treats every non-empty string as True, so a small local
# model emitting "false"/"0" would sail through the confirm gate. Only explicit
# spellings are honored; every other value falls back to the caller's safe
# default (dry_run=True, confirm=False). Gate-owned apps/_lib/ has no as_bool
# helper yet (see issues/181 and proposals/_lib-requests.md), so this stays local.
_TRUE_BOOL = {"true", "1", "yes", "on"}
_FALSE_BOOL = {"false", "0", "no", "off"}


def _as_bool(value, default: bool) -> bool:
    """Strict boolean coercion: only explicit true/false spellings flip default."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        if value == 1:
            return True
        if value == 0:
            return False
        return default
    if isinstance(value, str):
        token = value.strip().lower()
        if token in _TRUE_BOOL:
            return True
        if token in _FALSE_BOOL:
            return False
    return default


def _app_config_from(params: dict, handler: Optional[AppHandler] = None) -> dict:
    cfg = params.get("_app_config")
    if isinstance(cfg, dict):
        return cfg
    if handler is not None:
        try:
            loaded = handler.ctx.get_app_config(params.get("agent_id", ""), _APP_ID)
            if isinstance(loaded, dict):
                return loaded
        except Exception:
            pass
    return {}


def _strip_prefix(path: str, n: int) -> str:
    """Strip n leading components from a diff a/b header path.

    Empty components are kept on purpose: a header like ``b//etc/passwd``
    becomes the absolute ``/etc/passwd`` after stripping one component, which
    the path guard then rejects instead of silently joining it under the work
    dir.
    """
    p = (path or "").strip()
    if not p or p == "/dev/null":
        return ""
    parts = p.replace("\\", "/").split("/")
    if n > 0:
        parts = parts[n:]
    return "/".join(parts)


def _fail_result(error: str, dry_run: bool = True, truncated: bool = False) -> dict:
    return {
        "success": False,
        "dry_run": dry_run,
        "would_apply": False,
        "changed": [],
        "hunks_applied": 0,
        "hunks_failed": 0,
        "failed_files": [],
        "written": False,
        "truncated": truncated,
        "error": error,
        "past_action_summary": f"patch_apply failed: {error}",
    }


def _parse_diff(text: str, strip_prefix: int, max_files: int, max_hunks: int):
    """Return (files, error, truncated).

    files: [{old, new, hunks:[{old_start, new_start, old_text, new_text,
                               added, removed}]}]
    """
    files = []
    lines = text.splitlines()
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        if line.startswith("--- "):
            old = line[4:].strip()
            new = ""
            if i + 1 < n and lines[i + 1].startswith("+++ "):
                new = lines[i + 1][4:].strip()
                i += 2
            else:
                i += 1
            current = {"old": old, "new": new, "hunks": []}
            files.append(current)
            # Collect the hunks belonging to this file section.
            while i < n and not lines[i].startswith("--- ") and not lines[i].startswith("diff "):
                hm = _HUNK_RE.match(lines[i])
                if not hm:
                    i += 1
                    continue
                hunk = {
                    "old_start": int(hm.group(1)),
                    "new_start": int(hm.group(3)),
                    "old_text": [],
                    "new_text": [],
                    "added": 0,
                    "removed": 0,
                }
                i += 1
                while i < n:
                    cl = lines[i]
                    if cl.startswith("@@") or cl.startswith("--- ") or cl.startswith("diff "):
                        break
                    if cl.startswith("\\"):  # "\ No newline at end of file"
                        i += 1
                        continue
                    if cl.startswith(" "):
                        hunk["old_text"].append(cl[1:])
                        hunk["new_text"].append(cl[1:])
                    elif cl.startswith("-"):
                        hunk["old_text"].append(cl[1:])
                        hunk["removed"] += 1
                    elif cl.startswith("+"):
                        hunk["new_text"].append(cl[1:])
                        hunk["added"] += 1
                    elif cl == "":
                        # bare blank line -> context
                        hunk["old_text"].append("")
                        hunk["new_text"].append("")
                    else:
                        break
                    i += 1
                current["hunks"].append(hunk)
        else:
            i += 1

    files = [f for f in files if f["hunks"]]
    truncated = False
    if len(files) > max_files:
        files = files[:max_files]
        truncated = True
    kept = []
    hcount = 0
    for f in files:
        room = max_hunks - hcount
        if room <= 0:
            truncated = True
            continue
        if len(f["hunks"]) > room:
            f["hunks"] = f["hunks"][:room]
            truncated = True
        hcount += len(f["hunks"])
        kept.append(f)
    if not kept:
        return [], "No unified diff hunks found (expected '--- a/path', '+++ b/path' and '@@' lines).", truncated
    return kept, "", truncated


def _matches(lines: list[str], idx: int, old: list[str]) -> bool:
    if idx < 0 or idx + len(old) > len(lines):
        return False
    return all(lines[idx + k] == old[k] for k in range(len(old)))


def _apply_hunks(lines: list[str], hunks: list[dict]):
    """Apply hunks atomically in memory. Returns (new_lines, applied, failed, added, removed)."""
    work = list(lines)
    delta = 0
    applied = failed = added = removed = 0
    for h in hunks:
        old = h["old_text"]
        new = h["new_text"]
        declared = h["old_start"] - 1 + delta
        match = declared if _matches(work, declared, old) else None
        if match is None:
            candidates = [k for k in range(len(work) - len(old) + 1) if _matches(work, k, old)]
            if len(candidates) == 1:
                match = candidates[0]
        if match is None:
            failed += 1
            continue
        work[match:match + len(old)] = new
        delta += len(new) - len(old)
        applied += 1
        added += h["added"]
        removed += h["removed"]
    return work, applied, failed, added, removed


def execute_patch_apply(params: dict, app_config: Optional[dict] = None) -> dict:
    cfg = app_config if isinstance(app_config, dict) else {}
    diff = params.get("diff") or ""
    dry_run = _as_bool(params.get("dry_run", True), True)
    if not isinstance(diff, str) or not diff.strip():
        return _fail_result("diff is required (a unified diff string)", dry_run=dry_run)
    confirm = _as_bool(params.get("confirm", False), False)
    working_dir = str(params.get("working_dir") or cfg.get("working_dir") or ".").strip() or "."
    strip_prefix = _coerce_int(params.get("strip_prefix", 1), 1, 0, 10)
    max_files = _coerce_int(params.get("max_files", 5), 5, 1, _MAX_FILES_CAP)
    max_hunks = _coerce_int(params.get("max_hunks", 40), 40, 1, _MAX_HUNKS_CAP)
    max_file_bytes = _coerce_int(params.get("max_file_bytes", 200000), 200000, 1, _MAX_FILE_BYTES_CAP)

    files, parse_error, truncated = _parse_diff(diff, strip_prefix, max_files, max_hunks)
    if parse_error:
        return _fail_result(parse_error, dry_run=dry_run, truncated=truncated)

    prepared = []
    failed_files = []
    hunks_applied = hunks_failed = 0
    changed = []
    for f in files:
        rel = _strip_prefix(f["new"] or f["old"], strip_prefix)
        if not rel:
            failed_files.append({"path": f["new"] or f["old"], "reason": "empty path after strip_prefix"})
            continue
        is_new = f["old"] == "/dev/null"
        candidate = rel if os.path.isabs(rel) else os.path.join(working_dir, rel)
        try:
            path = resolve_fs_path(
                candidate,
                app_config=cfg,
                default=working_dir,
                expect="file",
                must_exist=False if is_new else True,
                allow_missing_leaf=is_new,
            )
        except Exception as e:
            failed_files.append({"path": rel, "reason": str(e)})
            continue
        service_error = _service_path_error(path)
        if service_error:
            # Any failed file makes `clean` false, so the atomic write block
            # below cannot touch this path (or any other) in apply mode.
            failed_files.append({"path": rel, "reason": service_error})
            continue
        try:
            if os.path.exists(path):
                with open(path, "rb") as fh:
                    raw = fh.read(max_file_bytes + 1)
                if len(raw) > max_file_bytes:
                    truncated = True
                    failed_files.append({"path": rel, "reason": "file exceeds max_file_bytes"})
                    continue
                if b"\x00" in raw:
                    failed_files.append({"path": rel, "reason": "binary file skipped"})
                    continue
                lines = raw.decode("utf-8", errors="replace").splitlines()
            else:
                lines = []
        except Exception as e:
            failed_files.append({"path": rel, "reason": str(e)})
            continue

        new_lines, applied, fl, added, removed = _apply_hunks(lines, f["hunks"])
        hunks_applied += applied
        hunks_failed += fl
        if fl:
            failed_files.append({"path": rel, "reason": f"{fl} hunk(s) failed context match"})
        if applied:
            changed.append({
                "path": rel,
                "hunks": applied,
                "lines_added": added,
                "lines_removed": removed,
            })
        prepared.append({"path": path, "rel": rel, "lines": new_lines})

    clean = not failed_files and hunks_failed == 0
    written = False
    error = ""
    if not dry_run and not confirm:
        success = False
        error = "Confirm gate: set confirm=true (with dry_run=false) to write files."
    elif not clean:
        success = False
        error = "One or more hunks failed context matching or paths were blocked; no files written."
    elif dry_run:
        success = True
    else:
        try:
            for p in prepared:
                parent = os.path.dirname(p["path"]) or "."
                os.makedirs(parent, exist_ok=True)
                with open(p["path"], "w", encoding="utf-8") as fh:
                    fh.write("\n".join(p["lines"]))
                    if p["lines"]:
                        fh.write("\n")
            written = True
            success = True
        except Exception as e:
            success = False
            error = f"Write failed: {e}"

    result = {
        "success": success,
        "dry_run": dry_run,
        "would_apply": bool(dry_run and clean),
        "changed": changed,
        "hunks_applied": hunks_applied,
        "hunks_failed": hunks_failed,
        "failed_files": failed_files,
        "written": written,
        "truncated": truncated,
        "verify_hint": _VERIFY_HINT,
    }
    if error:
        result["error"] = error
    mode = "dry-run" if dry_run else "apply"
    result["past_action_summary"] = (
        f"patch_apply: {mode} -> {len(changed)} files, {hunks_applied} hunks applied, "
        f"{hunks_failed} failed" + (" (written)" if written else "")
        + ("" if success else " (blocked/error)")
    )
    return result


def _cap_lines(lines: list[str], limit: int = _INTERFACE_LINES) -> list[str]:
    if len(lines) <= limit:
        return lines
    return lines[: limit - 1] + [f"  ... ({len(lines) - limit + 1} more lines omitted)"]


def generate_patch_apply_interface(
    params: dict,
    tab_label: Optional[str] = None,
) -> str:
    result = params.get("result") or params.get("last_result")
    diff = params.get("diff") or ""
    working_dir = params.get("working_dir") or ""
    request_lines: list[str] = []
    if working_dir:
        request_lines.append(f"  Working dir: {working_dir}")
    if diff:
        request_lines.append(f"  Diff: {len(diff)} chars supplied")

    def success_lines(res: dict):
        mode = "dry-run" if res.get("dry_run") else "apply"
        lines = [
            f"  Mode: {mode}  would_apply={res.get('would_apply')}  written={res.get('written')}",
            f"  Hunks: {res.get('hunks_applied', 0)} applied, {res.get('hunks_failed', 0)} failed  "
            f"Files: {len(res.get('changed', []))}",
        ]
        if res.get("error"):
            lines.append(f"  Error: {res['error']}")
        for row in res.get("failed_files", [])[:4]:
            lines.append(f"  Blocked: {row.get('path')} ({row.get('reason')})")
        for row in res.get("changed", [])[:6]:
            lines.append(
                f"  {row.get('path')} (+{row.get('lines_added', 0)}/-{row.get('lines_removed', 0)}, "
                f"{row.get('hunks', 0)} hunk(s))"
            )
        if res.get("truncated"):
            lines.append("  (capped: files/hunks/bytes)")
        lines.append(f"  Verify: {res.get('verify_hint') or _VERIFY_HINT}")
        return lines

    rendered = build_interface(
        _APP_ID,
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Execute with {"diff": "<unified diff>", "dry_run": true}.',
    )
    return join_lines(_cap_lines(rendered.splitlines()))


class PatchApplyHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_patch_apply_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        cfg = _app_config_from(params, self)
        result = execute_patch_apply(params, app_config=cfg)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label:
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {"result": stored, "agent_id": params.get("agent_id", "")},
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or (
            f"patch_apply: {'dry-run' if result.get('dry_run') else 'apply'} "
            f"-> {len(result.get('changed', []))} files"
        )
