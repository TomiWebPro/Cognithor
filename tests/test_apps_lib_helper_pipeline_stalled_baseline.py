"""The apps/_lib shared-helper pipeline (#299).

COORDINATION.md:19 makes the gate the sole editor of `apps/_lib/`, and
issues/README.md defines the audit -> builder channel. #299 reported that
pipeline as stalled. Shared modules have since landed and been adopted, so
this tracks the module set and that the new modules have consumers. The other
observations (names still undefined, request statuses, stand-in markers) are
unchanged. The file keeps its original name.
No `apps/_lib/` edit (gate-owned) and no issue status flips.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest  # noqa: E402

from app_check import ROOT  # noqa: E402

LIB = ROOT / "apps" / "_lib"
REQUESTS = ROOT / "proposals" / "_lib-requests.md"

# A representative slice of the helper names requested in _lib-requests.md.
REQUESTED_HELPERS = (
    "as_bool", "coerce_int", "coerce_float", "cap_field_ex", "word_tokens",
    "collect_source_paths", "capped_json", "json_line", "agent_now",
    "as_list", "as_dict",
)

STANDIN_MARKER = re.compile(
    r"local stand-in|gate-owned|until gate lands|gate owns", re.IGNORECASE
)


def _lib_source() -> str:
    return "\n".join(
        p.read_text(encoding="utf-8", errors="replace") for p in LIB.glob("*.py")
    )


def test_lib_module_set_tracks_landed_shared_helpers() -> None:
    """#299: the shared helper modules that have landed so far."""
    names = sorted(p.name for p in LIB.glob("*.py"))
    assert names == [
        "__init__.py", "ast_utils.py", "dates.py", "diff.py", "fs.py",
        "interface.py", "net.py", "net_guard.py", "output.py", "params.py",
        "path_guard.py", "records.py", "regex.py", "results.py", "scan.py",
        "schedule.py", "snippet.py", "state.py",
    ], names
    for promised in ("text.py",):
        assert not (LIB / promised).exists(), promised


def test_requested_helpers_have_no_definition_known_baseline() -> None:
    """FIXED (#299, batch-e2): ``str_list`` landed; the rest are still open."""
    src = _lib_source()
    for helper in REQUESTED_HELPERS:
        assert not re.search(r"\bdef\s+" + helper + r"\s*\(", src), helper
        assert not re.search(r"^\s*" + helper + r"\s*=", src, re.MULTILINE), helper
    assert re.search(r"\bdef\s+str_list\s*\(", src)


def test_requests_show_no_status_ever_reports_a_landed_helper_known_baseline() -> None:
    """KNOWN BASELINE (#299): all request statuses are open, pending gate, or
    accepted-but-queued; none reports a helper as done/landed/built/shipped.
    """
    text = REQUESTS.read_text(encoding="utf-8", errors="replace")
    statuses = re.findall(r"^\*\*Status:\*\*\s*(.+)$", text, re.MULTILINE)
    assert len(statuses) >= 20, len(statuses)
    completed = [
        status for status in statuses
        if re.search(r"\b(done|landed|shipped|built|implemented)\b", status, re.I)
    ]
    assert completed == [], completed
    assert any(s.lower().startswith("accepted by gate") for s in statuses)
    assert any(s.lower().startswith("open") for s in statuses)
    assert any(s.lower().startswith("pending gate") for s in statuses)


def test_handlers_still_carry_local_standin_markers_known_baseline() -> None:
    """KNOWN BASELINE (#299): stand-ins still live in dozens of handlers."""
    marked: list[str] = []
    marker_count = 0
    for handler in (ROOT / "apps").glob("*/handler.py"):
        text = handler.read_text(encoding="utf-8", errors="replace")
        count = len(STANDIN_MARKER.findall(text))
        if count:
            marked.append(handler.parent.name)
            marker_count += count
    assert len(marked) >= 20, sorted(marked)
    assert marker_count >= 50, marker_count


def test_landed_helper_modules_have_consumers() -> None:
    """#299: a landed helper is adopted, not just added. This used to read the
    issue file that admitted no migration; the issue files have been cleared.
    """
    handlers = "\n".join(
        p.read_text(encoding="utf-8", errors="replace")
        for p in (ROOT / "apps").glob("*/*.py")
        if p.parent != LIB
    )
    for module in ("dates", "net", "net_guard", "records", "regex"):
        assert f"from apps._lib.{module} import" in handlers, module
