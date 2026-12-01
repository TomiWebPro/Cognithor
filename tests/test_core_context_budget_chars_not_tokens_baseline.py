"""Context budget is a hardcoded 32k-character ceiling decoupled from the token window (#498).

``core/app/app_manager.py:56`` fixes ``_DEFAULT_CONTEXT_CHAR_BUDGET = 32000``
with the comment "tune via `AppTabManager.context_char_budget`".
``AppTabManager.__init__`` (``:436``) takes ``context_char_budget`` as a
constructor-only argument defaulting to that constant. ``_apply_context_budget``
(``:1071``) gates on ``len("\\n".join(sections)) <= budget`` — characters, not
tokens — and takes no ``context_window`` argument. ``get_agent_context``
(``:1113``) accepts the agent's declared ``context_window: int = 4096`` but
calls ``_apply_context_budget(sections, filtered_records)`` (``:1176``) without
it, so the declared window never reaches the guardrail. The displayed count
uses the no-tiktoken fallback ``len(candidate) // 4`` (``:1229``) while the CW
handler renders ``pct = (used_tokens / max_tokens) * 100`` with no cap
(``core/context_window/handler.py:18-21``). None of the three production
``AppTabManager(...)`` constructions (``api_service/main.py:76``,
``sim_agent_service/simulator.py:150``, ``cli_service/interactive.py:122``)
passes ``context_char_budget``. With the deployed fallback, 32,000 characters
≈ 8,000 tokens ≈ 195% of the default 4,096-token window: compaction cannot
begin until the agent is already ~2× over its declared window.

This is not done #041 (which added the budget and left the derivation to the
builder), #205 (falsy stored ``context_window`` divergence), #257/#361
(non-numeric/null crashes), #298/#267 (fixed-point-loop waste), or #258/#259
(tab classes escaping the budget).

Observation smokes only (agent.md rule 1): structural facts (constant,
constructor-only plumbing, character gate, missing window argument, uncapped
percentage, three call sites without a budget) plus one functional build with
a 20k-char tab at ``context_window=1024`` that the harness leaves uncompacted
while the CW tab reads >100%. Pinned as a KNOWN BASELINE so deriving the
budget from ``context_window`` flips these pins. No code is edited and no
issue Status is flipped.
"""

from __future__ import annotations

import inspect
import logging
import re
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
from core.app.app_manager import (
    _DEFAULT_CONTEXT_CHAR_BUDGET,
    AppHandler,
    AppTabManager,
)
from core.context_window.handler import ContextWindowHandler
from log_service import DbLogHandler

APP = "list_directory"
BODY_LEN = 20000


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


class _SizedHandler(AppHandler):
    """Render a sized body so the assembled context crosses the kB range."""

    def generate_interface(self, params, tab_label=None) -> str:
        return "[BIG]\n" + "x" * int(params.get("n", 0))


def _tokens_and_usage(ctx: str) -> tuple[int, int, float]:
    tokens = re.search(r"Tokens:\s*([\d,]+)\s*/\s*([\d,]+)", ctx)
    usage = re.search(r"Usage:\s*([\d.]+)%", ctx)
    assert tokens is not None and usage is not None
    return (
        int(tokens.group(1).replace(",", "")),
        int(tokens.group(2).replace(",", "")),
        float(usage.group(1)),
    )


def test_default_budget_is_32000_chars_and_constructor_only_known_baseline() -> None:
    """KNOWN BASELINE (#498): the ceiling is a fixed 32k chars, set at build."""
    assert _DEFAULT_CONTEXT_CHAR_BUDGET == 32000
    params = inspect.signature(AppTabManager.__init__).parameters
    assert "context_char_budget" in params
    assert params["context_char_budget"].default is None
    assert "context_window" in inspect.signature(AppTabManager.get_agent_context).parameters


def test_budget_gate_counts_characters_without_the_window_known_baseline() -> None:
    """KNOWN BASELINE (#498): the gate measures chars and takes no window."""
    assert list(inspect.signature(AppTabManager._apply_context_budget).parameters) == [
        "self",
        "sections",
        "records",
    ]
    src = inspect.getsource(AppTabManager._apply_context_budget)
    assert 'len("\\n".join(sections))' in src
    assert "<= budget" in src
    assert "context_window" not in src


def test_context_window_never_reaches_the_budget_known_baseline() -> None:
    """KNOWN BASELINE (#498): `get_agent_context` drops the window at the call."""
    src = inspect.getsource(AppTabManager.get_agent_context)
    assert "context_window: int = 4096" in src
    assert "_apply_context_budget(sections, filtered_records)" in src


def test_displayed_usage_is_uncapped_known_baseline() -> None:
    """KNOWN BASELINE (#498): the CW percentage has no 100% ceiling."""
    src = inspect.getsource(ContextWindowHandler.generate_interface)
    assert "(used_tokens / max_tokens) * 100" in src
    assert "min(" not in src
    assert "max(" not in src.replace("max_tokens", "")
    mgr_src = inspect.getsource(AppTabManager.get_agent_context)
    assert "_count_tokens(candidate)" in mgr_src


def test_no_production_construction_sets_a_budget_known_baseline() -> None:
    """KNOWN BASELINE (#498): all three live constructions omit the budget."""
    from app_check import ROOT

    for rel in (
        "api_service/main.py",
        "sim_agent_service/simulator.py",
        "cli_service/interactive.py",
    ):
        src = (Path(ROOT) / rel).read_text(encoding="utf-8")
        assert "AppTabManager(" in src
        assert "context_char_budget" not in src


def test_small_window_reads_over_100_without_compaction_known_baseline() -> None:
    """KNOWN BASELINE (#498): a 20k-char tab at window=1024 is uncompacted at >100%."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            mgr = services["app_tab_mgr"]
            install_app(services, aid, APP)
            mgr.register_handler(APP, _SizedHandler())
            mgr.open_app(aid, APP, tab_label="Fat", params={"n": BODY_LEN})

            ctx = mgr.get_agent_context(
                aid, show_context_window=True, context_window=1024
            )
            assert "[compacted:" not in ctx
            used, maximum, pct = _tokens_and_usage(ctx)
            assert maximum == 1024
            assert used > maximum
            assert pct > 100.0
        finally:
            stop_services(services)


def test_control_small_session_stays_uncompacted_within_window() -> None:
    """Control (#498): an ordinary session compacts nothing and reads <=100%."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            mgr = services["app_tab_mgr"]
            ctx = mgr.get_agent_context(aid, show_context_window=True)
            assert "[compacted:" not in ctx
            used, maximum, pct = _tokens_and_usage(ctx)
            assert maximum == 4096
            assert used <= maximum
            assert pct <= 100.0
        finally:
            stop_services(services)
