"""Apply a reviewed unified diff back to path-guarded working-dir files.

Parse -> resolve paths through the shared guard -> match hunk context -> either
preview (dry-run, the default) or write behind an explicit confirm gate. Bounded
(files/hunks/bytes) and atomic (no writes if any hunk/path fails). stdlib +
apps._lib only; no shell, network or code execution.
"""
from __future__ import annotations

import os
import re
from typing import Optional

from apps._lib.interface import build_interface, join_lines, tab_result
from apps._lib.output import truncate_lines, truncate_text
from apps._lib.path_guard import (
    SERVICE_WRITE_DENIED,
    resolve_fs_path,
    service_path_error,
)
from core.app.app_manager import AppHandler
from apps._lib.results import failure_result

# Issue #288: shared service-source/config deny-list (apps/_lib/path_guard.py).
# Checked after resolve_fs_path and independent of app_config, so no
# fs_allow_roots / allowed_roots value can override it.
_WRITE_DENIED = SERVICE_WRITE_DENIED
_service_path_error = service_path_error

_APP_ID = "patch_apply"
_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_MAX_FILES_CAP = 20
_MAX_HUNKS_CAP = 100
_MAX_FILE_BYTES_CAP = 512_000
_INTERFACE_LINES = 50
# Issue #574: bound the reviewed diff persisted into tab params.
_MAX_STORED_DIFF_CHARS = 65536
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
    return failure_result("patch_apply", error,
                          defaults={"dry_run": dry_run, "would_apply": False, "changed": [], "hunks_applied": 0, "hunks_failed": 0, "failed_files": [], "written": False, "truncated": truncated},
                          summary=f"patch_apply failed: {error}")


def _parse_diff(text: str, strip_prefix: int, max_files: int, max_hunks: int):
    """Return (files, error, truncated).

    files: [{old, new, hunks:[{old_start, new_start, old_text, new_text,
                               added, removed}]}]
    Segmentation (headers vs hunk bodies) comes from the shared
    ``apps._lib.diff`` event stream (issue #491); aggregation is unchanged.
    """
    from apps._lib.diff import iter_diff_events
    files = []
    evs = [(k, p) for k, p in iter_diff_events(text, max_lines=10 ** 9)
           if k in ("minus", "plus", "hunk", "line")]
    i, n = 0, len(evs)
    while i < n:
        kind, payload = evs[i]
        if kind == "minus":
            old = payload[4:].strip()
            new = ""
            i += 1
            if i < n and evs[i][0] == "plus":
                new = evs[i][1][4:].strip()
                i += 1
            current = {"old": old, "new": new, "hunks": []}
            files.append(current)
            # Collect the hunks belonging to this file section.
            while i < n and evs[i][0] in ("hunk", "line"):
                if evs[i][0] == "line":
                    i += 1
                    continue
                hm = _HUNK_RE.match(evs[i][1])
                i += 1
                if not hm:
                    continue
                hunk = {
                    "old_start": int(hm.group(1)),
                    "new_start": int(hm.group(3)),
                    "old_text": [],
                    "new_text": [],
                    "added": 0,
                    "removed": 0,
                }
                while i < n and evs[i][0] == "line":
                    sub, txt = evs[i][1]
                    if sub == "ctx":
                        hunk["old_text"].append(txt)
                        hunk["new_text"].append(txt)
                    elif sub == "del":
                        hunk["old_text"].append(txt)
                        hunk["removed"] += 1
                    elif sub == "add":
                        hunk["new_text"].append(txt)
                        hunk["added"] += 1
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


def _result_rows(res: dict) -> list[str]:
    """Per-file outcome rows shared by the success and failure renders.

    Issue #435: the failure tab used to render only the generic error
    sentence, hiding which file was blocked and why. Both branches now show
    the same already-computed per-file diagnosis.
    """
    lines = []
    for row in (res.get("failed_files") or [])[:4]:
        lines.append(f"  Blocked: {row.get('path')} ({row.get('reason')})")
    for row in (res.get("changed") or [])[:6]:
        lines.append(
            f"  {row.get('path')} (+{row.get('lines_added', 0)}/-{row.get('lines_removed', 0)}, "
            f"{row.get('hunks', 0)} hunk(s))"
        )
    return lines


def generate_patch_apply_interface(
    params: dict,
    tab_label: Optional[str] = None,
) -> str:
    result = tab_result(params)
    diff = params.get("diff") or ""
    working_dir = params.get("working_dir") or ""
    request_lines: list[str] = []
    if working_dir:
        # Issue #521: one field must not dominate the tab; show length past the cap.
        _wd, _wtr, _ = truncate_text(str(working_dir), max_chars=200, marker="...")
        request_lines.append(f"  Working dir: {_wd}" + (f" ({len(str(working_dir))} chars)" if _wtr else ""))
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
        lines.extend(_result_rows(res))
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
    if isinstance(result, dict) and not result.get("success"):
        # Issue #435: build_interface's error branch renders only the generic
        # sentence; append the per-file diagnosis so the model sees which
        # file was blocked and why without re-reading the earlier result.
        extra = _result_rows(result)
        if extra:
            rendered = rendered + "\n" + "\n".join(extra)
    capped = _cap_lines(rendered.splitlines())
    # Issue #521: bound the whole interface regardless of any single field.
    text = join_lines(capped)
    out, _, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    return out


class PatchApplyHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_patch_apply_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        cfg = _app_config_from(params, self)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        # Issue #574: fall back to the tab's stored reviewed diff so a
        # follow-up apply need not repaste it. Explicit diff always wins.
        exec_params = params
        if not (params.get("diff") or "") and tab_label and getattr(self, "ctx", None) is not None:
            try:
                import json as _json
                for row in self.ctx.list_open_tabs(params.get("agent_id", "")) or []:
                    if not isinstance(row, dict):
                        continue
                    if row.get("app_id") != _APP_ID:
                        continue
                    if tab_label and row.get("tab_label") != tab_label:
                        continue
                    raw = row.get("params") or "{}"
                    try:
                        tab_params = _json.loads(raw) if isinstance(raw, str) else raw
                    except (ValueError, TypeError):
                        continue
                    stored_diff = tab_params.get("diff", "")
                    if stored_diff:
                        exec_params = dict(params)
                        exec_params["diff"] = stored_diff
                        if not exec_params.get("working_dir") and tab_params.get("working_dir"):
                            exec_params["working_dir"] = tab_params["working_dir"]
                    break
            except Exception:
                pass
        result = execute_patch_apply(exec_params, app_config=cfg)
        if tab_label:
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            # Issue #574: keep the reviewed diff with the tab (bounded) so a
            # follow-up apply need not repaste it.
            _diff = params.get("diff") or ""
            if len(_diff) > _MAX_STORED_DIFF_CHARS:
                _diff = _diff[:_MAX_STORED_DIFF_CHARS]
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {"result": stored,
                           "working_dir": params.get("working_dir", ""),
                           "diff": _diff,
                           "agent_id": params.get("agent_id", "")},
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or (
            f"patch_apply: {'dry-run' if result.get('dry_run') else 'apply'} "
            f"-> {len(result.get('changed', []))} files"
        )
