"""The apps/_lib shared-helper pipeline is stalled (#299).

COORDINATION.md:19 makes the gate the sole editor of `apps/_lib/`, and
issues/README.md defines the audit -> builder channel. This observation pins
the systemic state reported in #299: only the original four helper modules
exist, none of the 37 filed request helpers is defined there, every request
status is still unbuilt (open / pending gate / "accepted ... queued"), and
dozens of app handlers still carry "local stand-in / gate-owned" markers. The
`done` helper issues' builder notes admit no helper and no consumer migration
happened. Pinned as KNOWN BASELINE so landing a helper flips these assertions.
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
    """#299/#333: the shared network guard landed as `net_guard.py`."""
    names = sorted(p.name for p in LIB.glob("*.py"))
    assert names == [
        "__init__.py", "ast_utils.py", "diff.py", "fs.py", "interface.py",
        "net_guard.py", "output.py", "params.py", "path_guard.py",
        "records.py", "results.py", "scan.py", "schedule.py", "snippet.py",
        "state.py",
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


def test_done_helper_issue_notes_admit_no_helper_landed_known_baseline() -> None:
    """KNOWN BASELINE (#299): a `done` helper issue explicitly records that no
    _lib edit and no consumer migration occurred, so its status is misleading.
    """
    issue_106 = ROOT / "issues" / "106-shared-output-clean-str-helper.md"
    if not issue_106.exists():
        issue_106 = next((ROOT / "issues").glob("106-*.md"))
    text = issue_106.read_text(encoding="utf-8", errors="replace")
    assert "- Status: done" in text
    assert re.search(r"no\s+`?_lib/?`?\s*edit", text, re.IGNORECASE), text
