"""``max_url_chars`` bounds the URL it names (#417).

Both ``source_rank`` and ``search_pool`` declare a config knob labelled
"Per URL/title/snippet char cap (max 1000)". The URL used to be stored
verbatim while ``title`` and ``snippet`` were capped; it is now cut to the same
value before it reaches results and persisted state. The file keeps its
original name.

Observation smokes: structural facts plus functional calls with a 50,000-char
source URL and a 300-char cap — never interface wording.
"""

from __future__ import annotations

import json
from pathlib import Path

from app_check import ROOT, load_manifest

from apps.search_pool.handler import execute_search_pool, generate_search_pool_interface
from apps.source_rank.handler import execute_source_rank, generate_source_rank_interface

CONFIG = {"max_url_chars": 300}
LONG_URL = "https://sources.example/path/" + ("L" * 50000)
SHORT_URL = "https://sources.example/brief"


def _source(app_id: str) -> str:
    return (Path(ROOT) / "apps" / app_id / "handler.py").read_text(encoding="utf-8")


def _cap_declaration(app_id: str) -> str:
    for cfg in load_manifest(app_id).get("config_schema", []):
        if cfg.get("name") == "max_url_chars":
            return str(cfg.get("description", ""))
    return ""


def test_source_rank_declared_url_cap_caps_the_url() -> None:
    """#417: ranked/best/fetch_params URLs honour max_url_chars."""
    assert "Per URL/title/snippet char cap" in _cap_declaration("source_rank")
    src = _source("source_rank")
    assert '"url": capped_url,' in src
    assert '"title": _cap(item.get("title"), max_url_chars)' in src
    assert '"snippet": _cap(item.get("snippet"), max_url_chars)' in src

    result = execute_source_rank(
        {
            "sources": [{
                "url": LONG_URL,
                "title": "T" * 1000,
                "snippet": "S" * 1000,
                "date": "2026-01-01",
            }],
            "trusted_domains": "sources.example",
            "reference_date": "2026-06-01",
        },
        CONFIG,
    )
    assert result["success"] is True
    assert result["ranked"][0]["url"] == LONG_URL[:300]
    assert result["best"]["url"] == LONG_URL[:300]
    assert result["fetch_params"]["url"] == LONG_URL[:300]


def test_search_pool_declared_url_cap_caps_the_url() -> None:
    """#417: pooled/persisted URLs honour max_url_chars."""
    assert "Per URL/title/snippet char cap" in _cap_declaration("search_pool")
    src = _source("search_pool")
    assert 'row = {"url": url, "query": label or "(no query)"}' in src
    assert "_cap_ex(item.get(\"title\"), max_url_chars)" in src
    assert "_cap_ex(item.get(\"snippet\"), max_url_chars)" in src

    sets_json = json.dumps([{
        "query": "q",
        "results": [{"url": LONG_URL, "title": "T" * 1000, "snippet": "S" * 1000}],
    }])
    result = execute_search_pool({"op": "pool", "sets_json": sets_json}, CONFIG)
    assert result["success"] is True
    assert result["sources"][0]["url"] == LONG_URL[:300]
    # The same cut URL is what goes into authoritative tab state.
    assert result["_state"]["rows"][0]["url"] == LONG_URL[:300]


def test_render_is_bounded_only_by_generic_cap_not_the_declared_knob_known_baseline() -> None:
    """KNOWN BASELINE (#417): the tab render ignores max_url_chars entirely.

    The interface generators take only ``params`` (no config), so the operator's
    declared 300-char URL cap cannot reach them. The only bound is the shared
    ~8000-char ``truncate_lines`` — the long URL is still paid for up to that
    generic ceiling, not the 300 chars the knob promises.
    """
    for app_id in ("source_rank", "search_pool"):
        src = _source(app_id)
        assert "truncate_lines(rendered, max_lines=_INTERFACE_LINES)" in src

    ranked = [{
        "url": LONG_URL, "domain": "sources.example", "score": 10, "reasons": [],
    }]
    best = {"url": LONG_URL, "domain": "sources.example", "score": 10}
    sr = generate_source_rank_interface(
        {"ranked": ranked, "best": best, "duplicates": 0}, tab_label="t"
    )
    sp = generate_search_pool_interface(
        {"sources": [{"url": LONG_URL, "domain": "sources.example", "query": "q"}]},
        tab_label="t",
    )
    for rendered in (sr, sp):
        assert "[truncated output" in rendered  # generic truncate_lines fired
        assert 7000 < len(rendered) < 9000  # ~8000 ceiling, not the declared 300
        assert LONG_URL not in rendered  # only the generic cap cut it
