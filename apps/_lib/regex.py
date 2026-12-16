"""Shared bounded-regex guard for app handlers (issue #284).

One contract replacing four divergent locals (code_grep, csv_table,
field_extract, run_diagnose): a static nested-quantifier veto plus a
wall-clock search that can interrupt a single catastrophic match. The
vetting follows nested groups (catching ``((a+))+`` as well as ``(a+)+``);
the search uses a one-shot SIGALRM on the main thread with save/restore
semantics, falling back to a cooperative deadline check off-main-thread.
Callers keep their own user-facing errors (``"regex rejected…"`` /
``"regex execution timeout"``).
"""
from __future__ import annotations

import re
import signal
import threading
import time
from typing import Optional

NESTED_QUANT_RE = re.compile(r"\([^()]*(\+|\*|\{|\|)[^()]*\)(\+|\*|\{)")

_GROUP_QUANTS = ("+", "*", "{")


def has_nested_quant(pattern: str) -> bool:
    """Reject a group carrying a quantifier when its body also quantifies.

    Walks the pattern with a per-group stack (skipping escapes and character
    classes), catching ``((a+))+``, ``(((a+)))+``, ``(a+(b+))+`` as well as
    the classic ``(a+)+`` / ``(a|a)*`` shapes, while still allowing ``(a)+``
    and plain ``a+``. Strictly more precise than :data:`NESTED_QUANT_RE`
    (escaped quantifiers do not count).
    """
    body_quant: list[bool] = []
    i = 0
    n = len(pattern)
    while i < n:
        ch = pattern[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "[":
            j = i + 1
            if j < n and pattern[j] == "^":
                j += 1
            while j < n:
                if pattern[j] == "\\":
                    j += 2
                    continue
                if pattern[j] == "]":
                    break
                j += 1
            i = j + 1
            continue
        if ch == "(":
            body_quant.append(False)
            i += 1
            continue
        if ch == ")":
            if body_quant:
                inner = body_quant.pop()
                quantified = i + 1 < n and pattern[i + 1] in _GROUP_QUANTS
                if quantified and inner:
                    return True
                if body_quant and (inner or quantified):
                    body_quant[-1] = True
            i += 1
            continue
        if ch in "+*{|" and body_quant:
            body_quant[-1] = True
        i += 1
    return False


class RegexTimeout(Exception):
    """Raised when the bounded-regex wall-clock budget is exhausted."""


def _raise_regex_timeout(signum, frame):
    raise RegexTimeout()


def bounded_search(pattern: str, text: str, *, deadline: float,
                   flags: int = 0):
    """``re.search`` with a real wall-clock deadline.

    A one-shot SIGALRM interrupts the C regex engine itself on the main
    thread, so a single catastrophic search cannot stall the turn; handler
    and timer are restored in ``finally``. Off the main thread the
    cooperative deadline check and the caller's bounded input remain the
    mitigation. Raises :class:`RegexTimeout` on exhaustion.
    """
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise RegexTimeout()
    if (threading.current_thread() is not threading.main_thread()
            or not hasattr(signal, "SIGALRM") or not hasattr(signal, "setitimer")):
        # No interruptible interval timer on this platform (Windows): the
        # cooperative deadline and the caller's bounded input stay the
        # mitigation, exactly as when running off the main thread.
        return re.search(pattern, text, flags)
    old_handler = signal.getsignal(signal.SIGALRM)
    old_timer = signal.getitimer(signal.ITIMER_REAL)
    try:
        signal.signal(signal.SIGALRM, _raise_regex_timeout)
        signal.setitimer(signal.ITIMER_REAL, remaining)
        return re.search(pattern, text, flags)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0.0)
        signal.signal(signal.SIGALRM, old_handler or signal.SIG_DFL)
        if old_timer[0]:
            signal.setitimer(signal.ITIMER_REAL, old_timer[0], old_timer[1])
