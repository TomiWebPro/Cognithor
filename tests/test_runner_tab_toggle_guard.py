"""Tab hide/unhide oscillation is stopped; ordinary tab management is not (Q34).

The evaluation saw models hide a tab, reveal it and hide it again for up to 28
turns. Each turn differs from the previous one, so the exact-repeat guard never
fired.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import install_app, make_services, stop_services
from core.agent.runner import AgentRunner
from core.agent.toggle_guard import (
    HINT_AT_REVERSALS,
    STALL_AT_REVERSALS,
    TOGGLE_HINT_TEXT,
    TabToggleGuard,
)
from endpoint.providers import UsageInfo
from log_service import DbLogHandler


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


def _hide(tab: str) -> dict:
    return {"command": "hide", "data": {"tab_id": tab, "status": "hidden"}}


def _show(tab: str) -> dict:
    return {"command": "unhide", "data": {"tab_id": tab, "status": "visible"}}


def _work() -> dict:
    return {"command": "execute", "app_id": "read_from_file", "data": {"success": True}}


def _observe(turns: list[list[dict]]) -> list[int]:
    guard = TabToggleGuard()
    return [guard.observe(turn) for turn in turns]


def test_single_tab_loop_is_hinted_then_stalled() -> None:
    counts = _observe([[_hide("a")], [_show("a")]] * 3)

    assert counts[2] == HINT_AT_REVERSALS
    assert counts[4] == STALL_AT_REVERSALS


def test_two_tab_swap_loop_is_caught() -> None:
    counts = _observe([[_hide("a"), _show("b")], [_hide("b"), _show("a")]] * 3)

    assert counts[4] >= STALL_AT_REVERSALS


def test_looking_around_or_failing_does_not_hide_the_loop() -> None:
    idle = [{"command": "tabs", "data": []}]
    failed = [{"command": "hide", "data": {"type": "error", "error": "Tab 'x' not found"}}]
    counts = _observe([
        [_hide("a")], idle, [_show("a")], failed, [_hide("a")], [_show("a")], [_hide("a")],
    ])

    assert counts[-1] == STALL_AT_REVERSALS


@pytest.mark.parametrize("turns", [
    # Tidying up: different tabs, each toggled once.
    [[_hide(t)] for t in "abcdefgh"],
    # Bulk hide then bulk restore is one reversal, however many tabs it moves.
    [[_hide(t) for t in "abcdef"], [_show(t) for t in "abcdef"]],
    # Repeating the same toggle never leaves the state (exact-repeat's job).
    [[_hide("a")]] * 6,
    # Swapping the visible file around real work, many times over.
    [[_hide("a"), _show("b")], [_work()], [_hide("b"), _show("a")], [_work()]] * 5,
    # The toggle travels in the same turn as the work.
    [[_hide("a"), _work()], [_show("a"), _work()]] * 5,
    [None, [], [_work()]],
])
def test_normal_tab_management_never_reaches_the_hint(turns) -> None:
    assert max(_observe(turns)) < HINT_AT_REVERSALS


class _ScriptedEndpoint:
    def __init__(self, responses):
        self.responses = list(responses)
        self.prompts: list[str] = []
        self.tracker = self

    def chat(self, messages, **kwargs):
        self.prompts.append(messages[-1].content)
        return self.responses.pop(0), UsageInfo(
            input_tokens=10, output_tokens=5, cost=0.001, model="fake-model")

    def record_run(self, **kwargs):
        pass


def test_run_loop_stops_an_oscillating_model_but_not_a_working_one() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            install_app(services, aid, "read_from_file")
            spec = Path(tmp) / "spec.md"
            spec.write_text("hello\n", encoding="utf-8")
            tab_id, _ = services["app_tab_mgr"].open_app(
                aid, "read_from_file", tab_label="spec.md")
            hide = json.dumps({"command": "hide", "tab_id": tab_id})
            show = json.dumps({"command": "unhide_tab", "tab_id": tab_id})
            read = json.dumps({"command": "execute", "app_id": "read_from_file",
                               "action": {"filePath": str(spec)}})

            def loop(script):
                endpoint = _ScriptedEndpoint(script)
                runner = AgentRunner(
                    app_tab_mgr=services["app_tab_mgr"], endpoint_mgr=endpoint,
                    agent_mgr=services["agent_mgr"],
                    past_actions_svc=services["past_actions_svc"],
                    notes_manager=services["notes_manager"],
                    diary_svc=services["diary_svc"], alarm_svc=services["alarm_svc"],
                    agent_app_mgr=services["agent_app_mgr"], time_svc=services["time_svc"],
                )
                return runner.run_loop(aid, max_turns=20, max_seconds=60), endpoint

            result, endpoint = loop([hide, show] * 5)
            assert result["status"] == "stalled"
            assert result["stall_reason"] == "tab_toggle"
            assert result["turn_count"] == 5
            # One corrective hint, visible to the model before it is stopped.
            assert result["hints"]["repeat"] == 1
            assert TOGGLE_HINT_TEXT not in endpoint.prompts[2]
            assert TOGGLE_HINT_TEXT in endpoint.prompts[3]

            result, _ = loop([hide, read, show, read, hide, read, show, "All done."])
            assert result["status"] == "completed"
            assert result["stall_reason"] is None
        finally:
            stop_services(services)
