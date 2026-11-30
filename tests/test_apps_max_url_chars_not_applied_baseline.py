"""``max_url_chars`` is advertised as a URL cap but never bounds the URL (#417).

Both ``source_rank`` and ``search_pool`` declare a config knob labelled
"Per URL/title/snippet char cap (max 1000)". In practice ``_rank`` /
``_normalize_row`` cap the ``title`` and ``snippet`` fields with that value but
store the normalized URL verbatim as ``"url": norm`` / ``"url": canonical``.
The unbounded URL then flows into the result, the rendered tab lines and the
persisted tab params, and is re-paid on every context rebuild (agent.md rule 1).
An operator who sets ``max_url_chars=300`` gets no bound on the very field the
knob names.

Observation smokes: structural facts (manifest promise, capped title/snippet vs
uncapped url assignment) plus functional calls showing a 50,000-char source URL
survives the declared 300-char cap in results, persisted state and the rendered
interface — never interface wording. Pinned as a KNOWN BASELINE so an app-local
URL cap (or an honest manifest) flips these. No app or shared-lib edits.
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


def test_source_rank_declared_url_cap_never_caps_the_url_known_baseline() -> None:
    """KNOWN BASELINE (#417): ranked/best/fetch_params URLs ignore max_url_chars."""
    assert "Per URL/title/snippet char cap" in _cap_declaration("source_rank")
    src = _source("source_rank")
    assert '"url": norm,' in src  # no _cap()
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
    assert len(result["ranked"][0]["url"]) > 300
    assert len(result["best"]["url"]) > 300
    assert len(result["fetch_params"]["url"]) > 300


def test_search_pool_declared_url_cap_never_caps_the_url_known_baseline() -> None:
    """KNOWN BASELINE (#417): pooled/persisted URLs ignore max_url_chars."""
    assert "Per URL/title/snippet char cap" in _cap_declaration("search_pool")
    src = _source("search_pool")
    assert 'row = {"url": canonical, "query": label or "(no query)"}' in src  # no cap
    assert "_cap_ex(item.get(\"title\"), max_url_chars)" in src
    assert "_cap_ex(item.get(\"snippet\"), max_url_chars)" in src

    sets_json = json.dumps([{
        "query": "q",
        "results": [{"url": LONG_URL, "title": "T" * 1000, "snippet": "S" * 1000}],
    }])
    result = execute_search_pool({"op": "pool", "sets_json": sets_json}, CONFIG)
    assert result["success"] is True
    assert len(result["sources"][0]["url"]) > 300
    # The uncapped URL is also persisted into authoritative tab state.
    assert len(result["_state"]["rows"][0]["url"]) > 300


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
