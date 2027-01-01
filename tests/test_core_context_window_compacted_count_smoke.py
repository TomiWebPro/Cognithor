"""core/context window build smoke: finalized count matches the returned context.

With the no-tiktoken fallback (the deployed config), ``get_agent_context``
converges the ``__context_window__`` count on the exact length of the context it
returns (``len(context) // 4``, issue #157). Sibling smokes check only that the
count is *smaller* after the soft char budget compacts tabs, or that a number
appears in stored text; none check that the finalized figure equals the actual
fallback count of the compacted context they return.

Forcing the fallback deterministically, this file observes that numeric
fixed point across generous, compacted and re-budgeted builds, plus the fact
that compaction stays assembly-time only (stored tab text never changes).

Observations are numeric fields and stored text identity — never the rendered
interface wording or compaction marker prose.
"""

from __future__ import annotations

import datetime
import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
from core.app import app_manager as app_manager_mod
from core.app.app_manager import AppHandler
from core.time.time_service import TimeService
from log_service import DbLogHandler

APP = "list_directory"
BODY = "Z" * 300


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (harness artifact, see siblings)."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


@pytest.fixture(autouse=True)
def _force_token_fallback(monkeypatch):
    """Remove any tokenizer so the len//4 accounting path is deterministic."""
    monkeypatch.setattr(app_manager_mod, "_TIKTOKEN_ENCODING", None)
    monkeypatch.setattr(app_manager_mod, "_TIKTOKEN_AVAILABLE", False)


class _FatHandler(AppHandler):
    def generate_interface(self, params, tab_label=None) -> str:
        return f"[FAT:{tab_label}]\n" + BODY

    def execute(self, params: dict) -> dict:
        return {"success": True}


def _setup(tmp: Path):
    services, aid = make_services(tmp)
    mgr = services["app_tab_mgr"]
    install_app(services, aid, APP)
    mgr.register_handler(APP, _FatHandler())
    tab_ids = [mgr.open_app(aid, APP, tab_label=f"t{i}", params={})[0]
               for i in range(3)]
    stored = {t.id: t.interface_text for t in mgr.list_open_apps(aid)}
    return services, aid, mgr, tab_ids, stored


def _cw(mgr, aid: str):
    """Re-fetch the CW record each build (list_open_apps returns fresh objects)."""
    tabs = [t for t in mgr.list_open_apps(aid)
            if t.app_id == "__context_window__"]
    assert len(tabs) == 1
    return tabs[0]


def _build(mgr, aid: str, budget: int, cap: int) -> str:
    mgr.context_char_budget = budget
    return mgr.get_agent_context(
        aid, show_context_window=True, context_window=cap)


def test_finalized_count_matches_returned_context_in_both_builds() -> None:
    """Generous and compacted builds each report len(returned_context)//4."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid, mgr, _tabs, _stored = _setup(Path(tmp))
        try:
            generous = _build(mgr, aid, 1_000_000, 4096)
            g_params = json.loads(_cw(mgr, aid).params)
            compacted = _build(mgr, aid, 5, 4096)
            c_tab = _cw(mgr, aid)
            c_params = json.loads(c_tab.params)

            assert g_params["used_tokens"] == len(generous) // 4
            assert c_params["used_tokens"] == len(compacted) // 4
            assert 0 < c_params["used_tokens"] < g_params["used_tokens"]
            assert len(compacted) < len(generous)
            assert "[+3 tabs hidden by context budget" in compacted
            assert BODY not in compacted
            assert f'{c_params["used_tokens"]:,}' in c_tab.interface_text
        finally:
            stop_services(services)


def test_rebuild_adopts_new_cap_and_re_finalizes_count() -> None:
    """A changed context_window cap is adopted; the count re-converges, no stale value."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid, mgr, _tabs, _stored = _setup(Path(tmp))
        try:
            _build(mgr, aid, 5, 4096)
            changed = _build(mgr, aid, 1_000_000, 512)
            tab = _cw(mgr, aid)
            params = json.loads(tab.params)

            assert params["max_tokens"] == 512
            assert params["used_tokens"] == len(changed) // 4
            assert f'{params["used_tokens"]:,}' in tab.interface_text
        finally:
            stop_services(services)


def test_compacted_rebuild_stable_and_leaves_stored_text_untouched(monkeypatch) -> None:
    """A repeat compacted build returns identical text/params and writes no tab text."""
    # The Time tab shows seconds: stop the clock so both builds read the same one.
    fixed = datetime.datetime(2027, 1, 1, 9, 45, 37, tzinfo=datetime.timezone.utc)
    monkeypatch.setattr(TimeService, "now", lambda self: fixed)
    with tempfile.TemporaryDirectory() as tmp:
        services, aid, mgr, tab_ids, stored = _setup(Path(tmp))
        try:
            first = _build(mgr, aid, 5, 4096)
            first_params = json.loads(_cw(mgr, aid).params)
            second = _build(mgr, aid, 5, 4096)
            second_params = json.loads(_cw(mgr, aid).params)

            assert second == first
            assert second_params == first_params
            assert all(
                mgr.get_open_app(t, agent_id=aid).interface_text == stored[t]
                for t in tab_ids
            )
        finally:
            stop_services(services)
