"""Shared unified-diff parser for app handlers.

Owns exactly one file/hunk boundary contract: a line beginning ``+++ `` is a
file header ONLY outside a hunk; inside a hunk body it is added text.
Consumers keep their own aggregation (counts, symbols, defs) and their own
path normalization — the iterator only segments the stream.

Two views over one segmentation:

- :func:`iter_diff_events` — ordered ``(kind, payload)`` events:
  ``("git", raw_line)``, ``("minus", raw_line)``, ``("plus", raw_line)``,
  ``("hunk", raw_line)``, ``("line", (kind, text))`` with ``kind`` in
  ``{"add", "del", "ctx"}`` (prefix stripped; ``""`` arrives as
  ``("ctx", "")``). ``\\ No newline`` markers are swallowed.
- :func:`iter_diff` — ``(file_header, hunk)`` records grouped from the event
  stream for consumers that want per-file hunks directly.
"""
from __future__ import annotations

import re
from typing import Iterator, Optional

_D_GIT = re.compile(r"^diff --git\s+a/(?P<a>\S+)\s+b/(?P<b>\S+)")
_D_MINUS = re.compile(r"^---\s+(?P<path>.+?)\s*$")
_D_PLUS = re.compile(r"^\+\+\+\s+(?P<path>.+?)\s*$")
_D_HUNK = re.compile(r"^@@\s+-\d+(?:,\d+)?\s+\+\d+(?:,\d+)?\s+@@")
_HUNK_LINE = re.compile(r"^@@\s+-(?P<old>\d+)(?:,\d+)?\s+\+(?P<start>\d+)(?:,(?P<count>\d+))?\s+@@")
_NEW_FILE = "dev/null"


def _norm_path(path: str) -> str:
    p = (path or "").strip().strip("'\"")
    for prefix in ("b/", "a/", "./"):
        if p.startswith(prefix) and len(p) > len(prefix):
            p = p[len(prefix):]
            break
    p = p.replace("\\", "/")
    while "//" in p:
        p = p.replace("//", "/")
    return p.strip("/")


def iter_diff_events(text: Optional[str], *, max_lines: int = 5000
                     ) -> Iterator[tuple]:
    """Yield segmentation events with one header/body boundary contract."""
    lines = (text or "").splitlines()[:max_lines]
    in_hunk = False
    for raw in lines:
        if in_hunk:
            if _D_HUNK.match(raw):
                yield ("hunk", raw)
                continue
            if raw.startswith("--- ") or raw.startswith("diff "):
                in_hunk = False
                # fall through: re-process as a header below
            elif raw.startswith("+++ "):
                yield ("line", ("add", raw[1:]))
                continue
            elif raw.startswith("+"):
                yield ("line", ("add", raw[1:]))
                continue
            elif raw.startswith("-") and not raw.startswith("---"):
                yield ("line", ("del", raw[1:]))
                continue
            elif raw.startswith(" ") or raw == "":
                yield ("line", ("ctx", raw[1:] if raw else ""))
                continue
            elif raw.startswith("\\"):
                continue
            else:
                continue
        if raw.startswith("diff --git "):
            in_hunk = False
            yield ("git", raw)
            continue
        m = _D_MINUS.match(raw)
        if m:
            in_hunk = False
            yield ("minus", raw)
            continue
        m = _D_PLUS.match(raw)
        if m:
            in_hunk = False
            yield ("plus", raw)
            continue
        if _D_HUNK.match(raw):
            in_hunk = True
            yield ("hunk", raw)
            continue
        # outside a hunk, non-header lines carry no diff content
        continue


def iter_diff(text: Optional[str], *, max_lines: int = 5000,
              max_files: int = 200, max_hunks: int = 1000) -> Iterator[tuple[dict, dict]]:
    """Yield ``(file_header, hunk)`` records grouped from the event stream.

    ``file_header``: ``{"path": str, "old_path": str}``. ``hunk``:
    ``{"header": str, "new_start": int, "old_start": int,
    "added": [str], "removed": [str], "new_text": [str],
    "lines": [(kind, text)]}``.
    """
    cur: Optional[dict] = None
    hunk: Optional[dict] = None
    files = 0
    hunks = 0
    pending: list[tuple[dict, dict]] = []

    def flush():
        nonlocal hunk, hunks
        if hunk is not None and cur is not None and hunks < max_hunks:
            hunks += 1
            pending.append((cur, hunk))
        hunk = None

    for kind, payload in iter_diff_events(text, max_lines=max_lines):
        if kind == "git":
            flush()
            m = _D_GIT.match(payload)
            if m and files < max_files:
                files += 1
                cur = {"path": _norm_path(m.group("b")),
                       "old_path": _norm_path(m.group("a"))}
            elif m:
                cur = None
        elif kind == "minus":
            flush()
            m = _D_MINUS.match(payload)
            old = _norm_path(m.group("path")) if m else ""
            if old == _NEW_FILE:
                old = ""
            if cur is None and files < max_files:
                files += 1
                cur = {"path": "", "old_path": old}
            elif cur is not None:
                cur["old_path"] = old
        elif kind == "plus":
            flush()
            m = _D_PLUS.match(payload)
            new = _norm_path(m.group("path")) if m else ""
            if new == _NEW_FILE:
                new = ""
            if cur is None and files < max_files:
                files += 1
                cur = {"path": new, "old_path": ""}
            elif cur is not None:
                cur["path"] = cur["path"] or new
        elif kind == "hunk":
            flush()
            ml = _HUNK_LINE.match(payload)
            hunk = {"header": payload,
                    "new_start": int(ml.group("start")) if ml else 1,
                    "old_start": int(ml.group("old")) if ml else 1,
                    "added": [], "removed": [], "new_text": [], "lines": []}
        elif kind == "line":
            if hunk is None or cur is None:
                continue
            sub, txt = payload
            if sub == "add":
                hunk["added"].append(txt)
                hunk["new_text"].append(txt)
                hunk["lines"].append(("add", txt))
            elif sub == "del":
                hunk["removed"].append(txt)
                hunk["lines"].append(("del", txt))
            else:
                hunk["new_text"].append(txt)
                hunk["lines"].append(("ctx", txt))
    flush()
    yield from pending
