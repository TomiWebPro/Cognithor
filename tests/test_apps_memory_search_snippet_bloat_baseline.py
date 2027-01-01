"""memory_search uncapped result snippets (#278) — observation smoke.

``generate_memory_search_interface`` bounds only line *count*
(``_MAX_INTERFACE_LINES = 50``); every line's width is model-controlled via
``snippet_chars`` (up to 600). A model can therefore open the tab with
``{"max_results":100,"snippet_chars":600}`` and pay ~15 KB of snippet text on
every context rebuild from a single tab. ``MemorySearchHandler.execute`` also
writes the *entire* ``matches`` list (up to ~60 KB) into
``agent_open_apps.params.result`` with no size shaping. Because state is tabs
and not a transcript (agent.md rule 1), both costs recur on every turn.

Observation smokes: structural facts only (long snippet capped with a marker,
interface length bounded at a fixed line count, and execute stores only the
rendered subset plus counts), never wording. These assertions pin the fixed
(#278) behavior: a character budget on the render and shaped persistence.
"""

from __future__ import annotations

import json

from apps.memory_search.handler import generate_memory_search_interface

LONG_SNIPPET = "S" * 600
SHORT_SNIPPET = "brief"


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


def test_long_snippets_render_capped_at_a_fixed_line_count() -> None:
    """#278: rendered snippets stay under a fixed character budget."""
    # Rendered directly: open params may not seed ``result`` (#364).
    interfaces = {
        label: generate_memory_search_interface(
            {"result": _result(snippet)}, tab_label=label
        )
        for label, snippet in (("short", SHORT_SNIPPET), ("long", LONG_SNIPPET))
    }

    # Both results have 30 matches. The long snippets are capped per line with
    # a hidden-length marker, so the interface no longer grows with the
    # model-controlled snippet width.
    assert SHORT_SNIPPET in interfaces["short"]
    assert LONG_SNIPPET not in interfaces["long"]
    assert "chars)" in interfaces["long"]
    assert len(interfaces["long"]) <= 8000 + 200


def test_execute_persists_only_the_rendered_matches() -> None:
    """FIXED (#278): only the rendered subset of matches is persisted."""
    from apps.memory_search.handler import MemorySearchHandler

    class _FakeCtx:
        def get_memory_tiers(self, agent_id, tier, cap):
            if tier != "notes":
                return []
            return [(f"n{i}", "zebra " + "S" * 700, "now") for i in range(30)]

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
    # Shaped persistence: the rendered subset plus counts, not the full list.
    assert len(stored["matches"]) == 25
    assert stored["match_count"] == 30
    assert stored["truncated"] is True
    assert len(json.dumps(result["_update_tabs"])) < 15000
