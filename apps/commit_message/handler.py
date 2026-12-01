"""Read-only, deterministic commit-message drafter over a unified diff.

No subprocess, no writes, no commits, no network. Input is explicit diff `text`
(e.g. `text_diff`/`git diff` output) or a path-guarded diff file. Changed files,
hunks and added/deleted lines are parsed with the stdlib `re`, then turned into
a capped conventional-commit message plus a `ready` safety gate. Only
core.app.app_manager.AppHandler and apps._lib.* are imported.
"""
from __future__ import annotations

import os
import re
from collections import Counter
from typing import Optional

from apps._lib.interface import build_interface, tab_result, action_summary
from apps._lib.output import truncate_lines, truncate_text, mark_truncated, preview_lines
from apps._lib.path_guard import path_error_result, resolve_fs_path
from core.app.app_manager import AppHandler
from apps._lib.results import failure_result

_APP_ID = "commit_message"
_MAX_DIFF_CHARS = 40_000
_MAX_FILES = 30
_MAX_BODY_LINES = 30
_MAX_PATH_CHARS = 400
_MAX_SUBJECT_CHARS = 72
_MAX_SCOPE_CHARS = 40
_MAX_MESSAGE_CHARS = 4_000
_INTERFACE_MAX_LINES = 35
_INTERFACE_MAX_CHARS = 4_000

_ALLOWED_TYPES = ("feat", "fix", "docs", "refactor", "test", "chore", "perf", "build", "ci")
_RE_DIFF_GIT = re.compile(r"^diff --git a/(.+?) b/(.+)$")
_RE_PLUS_FILE = re.compile(r"^\+\+\+ (.+)$")
_RE_SYMBOL = re.compile(r"^\+?\s*(?:def|class)\s+([A-Za-z_]\w*)")
_RE_ADD_VERB = re.compile(r"^\+.*?\b(add|adds|added|adding|introduce|introduces|new)\b", re.I)

_RE_DOC = re.compile(r"(^|/)(docs?|documentation)/|\.(md|rst|txt)$", re.I)
_RE_TEST = re.compile(r"(^|/)tests?/|(^|/)test_[^/]+|^test_", re.I)
_RE_CI = re.compile(r"(^|/)\.github/|(^|/)\.gitlab|^\.circleci/|(^|/)Jenkinsfile$", re.I)
_RE_CONFIG = re.compile(
    r"(^|/)(Dockerfile|Makefile|Procfile)$|\.(yml|yaml|toml|ini|cfg|conf|json|lock)$"
    r"|(^|/)(requirements[^/]*\.txt|pyproject\.toml|setup\.cfg)$",
    re.I,
)
_RE_SCOPE_SANITISE = re.compile(r"[^A-Za-z0-9._/-]+")

_TYPE_VERB = {
    "feat": "add", "fix": "fix", "docs": "document", "refactor": "refactor",
    "test": "test", "chore": "chore", "perf": "improve", "build": "build", "ci": "ci",
}


def _coerce_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _coerce_bool(value, default: bool = True) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        s = value.strip().lower()
        if s in ("1", "true", "yes", "on"):
            return True
        if s in ("0", "false", "no", "off", ""):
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


def _fail(error: str) -> dict:
    return failure_result("commit_message", error,
                          defaults={"type": "", "scope": "", "subject": "", "body": [], "footer": "", "message": "", "files_changed": [], "ready": False},
                          summary=f"commit_message failed: {error}")


def _read_text_source(
    params: dict,
    cfg: dict,
    *,
    text_cap: int,
    byte_cap: int | None = None,
    label: str = "file",
    no_input_error: str | None = None,
    join_working_dir: bool = False,
    trim_path: bool = True,
    strip_nul: bool = False,
    error_with_path: bool = False,
):
    """Inline-text-or-guarded-file source loader (issue #120).

    Local stand-in for the shared helper requested in
    ``proposals/_lib-requests.md``; builders may not edit ``apps/_lib/``.
    Returns ``(text, source, truncated, error)`` and never raises for a bad
    input, so each caller keeps its own error policy and result shape:

    * ``text_cap`` — ``truncate_text`` cap for inline text and decoded bytes.
    * ``byte_cap`` — bytes read (cap+1) before truncation; defaults to ``text_cap``.
    * ``label`` — noun used in the binary-file error message.
    * ``no_input_error`` — exact error text when neither text nor path is given.
    * ``join_working_dir`` — resolve relative paths under ``working_dir`` when true.
    * ``trim_path`` — strip surrounding whitespace from the path before resolving.
    * ``strip_nul`` — drop NUL bytes beyond the sniff window after decoding.
    * ``error_with_path`` — return ``(error, raw_path)`` instead of a bare error.
    """
    if byte_cap is None:
        byte_cap = text_cap
    text = params.get("text")
    if isinstance(text, str) and text.strip():
        capped, trunc, _ = truncate_text(text, max_chars=text_cap)
        return capped, "text", trunc, None
    raw = str(params.get("path") or "").strip() if trim_path else params.get("path", "")
    if not raw or not str(raw).strip():
        return "", "", False, ValueError(
            no_input_error or f"no input: pass text or a path-guarded {label}"
        )
    wd = str(params.get("working_dir") or cfg.get("working_dir", ".") or ".").strip() or "."
    candidate = raw if os.path.isabs(raw) else (os.path.join(wd, raw) if join_working_dir else raw)
    try:
        resolved = resolve_fs_path(candidate, app_config=cfg, expect="file", must_exist=True)
        with open(resolved, "rb") as fh:
            data = fh.read(byte_cap + 1)
        file_trunc = len(data) > byte_cap
        if b"\0" in data[:8192]:
            raise ValueError(f"{label} appears to be binary (NUL byte found)")
        content = data[:byte_cap].decode("utf-8", errors="replace")
        if strip_nul:
            content = content.replace("\0", "")
        capped, text_trunc, _ = truncate_text(content, max_chars=text_cap)
        return capped, "path", (file_trunc or text_trunc), None
    except Exception as e:
        return "", "path", False, (e, raw) if error_with_path else e


def _read_source(params: dict, cfg: dict, max_chars: int):
    """Return (diff_text, source_label, truncated, error)."""
    return _read_text_source(
        params,
        cfg,
        text_cap=max_chars,
        byte_cap=max_chars,
        label="diff file",
        no_input_error="no input: pass text or a path-guarded diff file (path)",
        join_working_dir=True,
        error_with_path=True,
    )


def parse_diff(text: str):
    """Return (files, hunks, added_symbols, add_verbs)."""
    from apps._lib.diff import iter_diff_events  # shared boundary contract (issue #491)
    files: list[dict] = []
    by_path: dict[str, dict] = {}
    added_symbols: list[str] = []
    add_verbs = 0
    hunks = 0

    def get_file(path: str) -> dict:
        path = path.strip()
        if path not in by_path:
            label, _, _ = truncate_text(path, max_chars=_MAX_PATH_CHARS, marker="")
            row = {"path": label, "added": 0, "deleted": 0}
            by_path[path] = row
            files.append(row)
        return by_path[path]

    current: Optional[dict] = None
    for kind, payload in iter_diff_events(text, max_lines=10 ** 9):
        if kind == "git":
            m = _RE_DIFF_GIT.match(payload)
            if m:
                current = get_file(m.group(2) or m.group(1))
        elif kind == "plus":
            # Only reachable outside hunks: hunk-body '+++ ' lines arrive as
            # added text, closing the phantom-file hole.
            m = _RE_PLUS_FILE.match(payload)
            if m:
                path = m.group(1).strip()
                if path == "/dev/null":
                    continue
                if path.startswith("b/"):
                    path = path[2:]
                current = get_file(path)
        elif kind == "hunk":
            hunks += 1
        elif kind == "line":
            sub, content = payload
            if sub == "del":
                if current is not None:
                    current["deleted"] += 1
                continue
            if sub != "add":
                continue
            line = "+" + content
            if current is not None:
                current["added"] += 1
            sym = _RE_SYMBOL.match(line)
            if sym and sym.group(1) not in added_symbols:
                added_symbols.append(sym.group(1))
            if _RE_ADD_VERB.match(line):
                add_verbs += 1
    return files, hunks, added_symbols, add_verbs


def _infer_type(type_hint: str, paths: list[str], added_symbols: list[str], add_verbs: int) -> str:
    hint = str(type_hint or "").strip().lower()
    if hint in _ALLOWED_TYPES:
        return hint
    if paths and all(_RE_DOC.search(p) for p in paths):
        return "docs"
    # Issue #388: path identity outranks content hints — a test-only or
    # config-only diff that adds a symbol is a test/chore change, not a
    # feature. Check test/config before the symbol/verb feat branch.
    if paths and all(_RE_TEST.search(p) for p in paths):
        return "test"
    if paths and all(_RE_CONFIG.search(p) for p in paths):
        return "chore"
    if added_symbols or add_verbs:
        return "feat"
    if any(_RE_CI.search(p) for p in paths):
        return "ci"
    return "fix"


def _infer_scope(explicit: str, paths: list[str]) -> str:
    raw = str(explicit or "").strip()
    if not raw:
        tops = [p.split("/", 1)[0] for p in paths if "/" in p]
        if not tops:
            return ""
        raw = Counter(tops).most_common(1)[0][0]
    scope = _RE_SCOPE_SANITISE.sub("-", raw).strip("-/")
    scope, _, _ = truncate_text(scope, max_chars=_MAX_SCOPE_CHARS, marker="")
    return scope.strip("-/ ")


def _make_subject(ctype: str, added_symbols: list[str], files: list[dict]) -> str:
    if added_symbols:
        target = added_symbols[0]
    elif files:
        target = files[0]["path"].rstrip("/").split("/")[-1] or "files"
    else:
        target = "files"
    verb = _TYPE_VERB.get(ctype, "update")
    subject = f"{verb} {target}"
    subject, _, _ = truncate_text(subject, max_chars=_MAX_SUBJECT_CHARS, marker="")
    return subject.strip()


def execute_commit_message(params: dict, cfg: Optional[dict] = None) -> dict:
    cfg = cfg if isinstance(cfg, dict) else {}
    max_diff_chars = _coerce_int(
        params.get("max_diff_chars") if params.get("max_diff_chars") is not None
        else cfg.get("max_diff_chars", 8000),
        8000, 1, _MAX_DIFF_CHARS,
    )
    max_files = _coerce_int(
        params.get("max_files") if params.get("max_files") is not None
        else cfg.get("max_files", 12),
        12, 1, _MAX_FILES,
    )
    max_body_lines = _coerce_int(params.get("max_body_lines"), 10, 1, _MAX_BODY_LINES)
    secret_ok = _coerce_bool(
        params.get("secret_ok") if params.get("secret_ok") is not None else True,
        True,
    )

    diff_text, source, source_trunc, error = _read_source(params, cfg, max_diff_chars)
    if error is not None:
        if isinstance(error, tuple):
            err, raw_path = error
            outcome = path_error_result(err, raw_path)
            outcome["past_action_summary"] = f"commit_message failed: {outcome.get('error', '')}"
            return outcome
        return _fail(str(error))

    files, hunks, added_symbols, add_verbs = parse_diff(diff_text)
    paths = [f["path"] for f in files]
    has_diff = bool(files) or hunks > 0
    if not has_diff:
        return _fail("no diff lines found: pass a unified diff (e.g. text_diff/git diff output)")

    ctype = _infer_type(params.get("type_hint", ""), paths, added_symbols, add_verbs)
    scope = _infer_scope(params.get("scope", ""), paths)
    subject = _make_subject(ctype, added_symbols, files)

    cap_hit = len(files) > max_files
    files_changed = files[:max_files]
    body_rows = [f"+{f['added']}/-{f['deleted']} {f['path']}" for f in files_changed]
    body_cap = len(body_rows) > max_body_lines
    body = body_rows[:max_body_lines]

    footer = "" if secret_ok else "Review before commit: code_scan reported findings"
    head = f"{ctype}({scope}): {subject}" if scope else f"{ctype}: {subject}"
    parts = [head]
    if body:
        parts.append("\n".join(body))
    if footer:
        parts.append(footer)
    message = "\n\n".join(parts)
    message, message_trunc, _ = truncate_text(message, max_chars=_MAX_MESSAGE_CHARS)

    result = {
        "success": True,
        "type": ctype,
        "scope": scope,
        "subject": subject,
        "body": body,
        "footer": footer,
        "message": message,
        "files_changed": files_changed,
        "ready": bool(secret_ok and has_diff),
        "hunks": hunks,
        "diff_chars": len(diff_text),
        "source": source,
        "truncated": bool(source_trunc or cap_hit or body_cap or message_trunc),
        "past_action_summary": mark_truncated(
            f"commit_message: ready={bool(secret_ok and has_diff)} type={ctype} "
            f"files={len(files_changed)}",
            (source_trunc or cap_hit or body_cap or message_trunc)
        ),
    }
    return result


def generate_commit_message_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = tab_result(params)
    res = result or {}

    request_lines: list[str] = []
    if params.get("text") or res.get("source") == "text":
        n = res.get("diff_chars") or (len(str(params.get("text", ""))) if params.get("text") else 0)
        request_lines.append(f"  Input: text ({n} chars)")
    elif params.get("path") or res.get("path"):
        # Issue #500: cap the display; execute keeps the full value.
        raw_path = params.get('path') or res.get('path')
        request_lines.append(f"  Input: path {truncate_text(str(raw_path), max_chars=200, marker='...')[0]}")

    def success_lines(r: dict):
        lines = [
            f"  Ready: {r.get('ready')}  Type: {r.get('type')}({r.get('scope')})",
            "  Message:",
        ]
        for ml in str(r.get("message", "")).splitlines():
            lines.append("    " + ml)
        lines.append("")
        rows = [
            f"{i}. +{f.get('added', 0)}/-{f.get('deleted', 0)} {f.get('path', '')}"
            for i, f in enumerate(r.get("files_changed", []), 1)
        ]
        if rows:
            lines.extend(preview_lines(rows, max_lines=_INTERFACE_MAX_LINES, max_chars=_INTERFACE_MAX_CHARS,
                         blank=False, marker="  ... (rows truncated)"))
        else:
            lines.append("  (no changed files)")
        if r.get("truncated"):
            lines.append("  (capped: diff/files/body)")
        lines.append("  Verify: re-run code_scan / git before committing.")
        return lines

    text = build_interface(
        _APP_ID,
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Execute with {"text": "<unified diff>"} or {"path": "change.diff"}.',
    )
    out, _, _, _ = truncate_lines(
        text, max_lines=_INTERFACE_MAX_LINES, max_chars=_INTERFACE_MAX_CHARS,
    )
    return out


class CommitMessageHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_commit_message_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        cfg = _app_config_from(params, self)
        result = execute_commit_message(params, cfg)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label:
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            result["_update_tabs"] = [
                {
                    "app_id": _APP_ID,
                    "tab_label": tab_label,
                    "params": {"result": stored, "agent_id": params.get("agent_id", "")},
                }
            ]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return action_summary(result, "commit_message", (
            f"commit_message: ready={result.get('ready')} type={result.get('type')} "
            f"files={len(result.get('files_changed', []))}"
        ))
