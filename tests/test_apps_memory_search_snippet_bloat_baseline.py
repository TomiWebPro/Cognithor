"""memory_search uncapped result snippets (#278) — observation smoke.

``generate_memory_search_interface`` bounds only line *count*
(``_MAX_INTERFACE_LINES = 50``); every line's width is model-controlled via
``snippet_chars`` (up to 600). A model can therefore open the tab with
``{"max_results":100,"snippet_chars":600}`` and pay ~15 KB of snippet text on
every context rebuild from a single tab. ``MemorySearchHandler.execute`` also
writes the *entire* ``matches`` list (up to ~60 KB) into
``agent_open_apps.params.result`` with no size shaping. Because state is tabs
and not a transcript (agent.md rule 1), both costs recur on every turn.

Observation smokes: structural facts only (long snippet survives verbatim,
interface length grows with model-controlled snippet width at a fixed line
count, and execute stores every match), never wording. The uncapped render and
unshaped persistence are pinned as KNOWN BASELINEs so a fix that adds a
character budget / stores only the rendered subset flips these assertions.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
from log_service import DbLogHandler

LONG_SNIPPET = "S" * 600
SHORT_SNIPPET = "brief"


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (shared harness artifact)."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


def _result(snippet: str) -> dict:
    matches = [
        {"tier": "notes", "label": f"n{i}", "snippet": snippet, "created": "now"}
        for i in range(30)
    ]
    return {
        "success": True,
        "query": "zebra",
        "tiers": "notes",
        "matches": matches,
        "match_count": 30,
        "returned_count": 30,
        "truncated": False,
    }


def test_long_snippets_render_uncapped_at_a_fixed_line_count() -> None:
    """KNOWN BASELINE (#278): ~15 KB of model-sized snippets per rebuild."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "memory_search")
            mgr = services["app_tab_mgr"]

            interfaces = {}
            for label, snippet in (("short", SHORT_SNIPPET), ("long", LONG_SNIPPET)):
                tab_id, _ = mgr.open_app(
                    aid, "memory_search", tab_label=label,
                    params={"result": _result(snippet)},
                )
                interfaces[label] = mgr.refresh_interface(tab_id, agent_id=aid) or ""

            # Both results have 30 matches, so both hit the same 50-line cap.
            # With no character budget the long snippets survive in full and
            # the interface grows by well over 10 KB.
            assert LONG_SNIPPET in interfaces["long"]
            assert len(interfaces["long"]) > len(interfaces["short"]) + 10000
        finally:
            stop_services(services)


def test_execute_persists_the_full_matches_list() -> None:
    """KNOWN BASELINE (#278): the whole result is written into tab params."""
    from apps.memory_search.handler import MemorySearchHandler

    class _FakeCtx:
        def get_memory_tiers(self, agent_id, tier, cap):
            if tier != "notes":
                return
            for i in range(30):
                yield (f"n{i}", "zebra " + "S" * 700, "now")

    handler = MemorySearchHandler(context=_FakeCtx())
    result = handler.execute({
        "agent_id": "agent-1",
        "query": "zebra",
        "max_results": 100,
        "snippet_chars": 600,
        "_tab_label": "Bloat",
    })

    assert result["success"] is True
    stored = result["_update_tabs"][0]["params"]["result"]
    # No shaping: every match, with its full snippet, is persisted verbatim.
    assert len(stored["matches"]) == 30
    assert sum(len(m["snippet"]) for m in stored["matches"]) > 15000
    assert len(json.dumps(result["_update_tabs"])) > 15000
