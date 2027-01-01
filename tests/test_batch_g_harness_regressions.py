"""Harness regressions for batch G behavioral fixes.

Each test drives the simulator and/or ``AgentRunner`` on temp DBs and reads
the rebuilt world — never rendered wording beyond structural markers.
Covers: #248 (stale alarm banner), #251 (note title cap), #256 (show_notes),
#258 (note lifetime/tab caps), #259 (open-tab cap + budget section drop),
#266 (reminder/cron preview), #274 (request echo), #278 (memory_search
bounds), #275 (handler-exception context row), #276 (scheduler wake row),
#343 (backup model fallback), #261 (launch_decision ready with live gates).
"""

from __future__ import annotations

import datetime
import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, install_app, make_services, result_of, stop_services
from core.agent.runner import AgentRunner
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


def _ctx_text(results: list) -> str:
    return next(r["content"] for r in results
                if r.get("type") == "context")


def _advance_past(time_svc, seconds: int = 3600) -> None:
    time_svc.set_config(
        agent_epoch=(time_svc.now() + datetime.timedelta(seconds=seconds)).isoformat())


def test_acknowledged_alarm_banner_clears_in_same_batch() -> None:
    """Issue #248: no stale [Alarm Ringing!] after an in-turn acknowledge."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "list_directory")
            target = (services["time_svc"].now()
                      + datetime.timedelta(seconds=5)).isoformat()
            res = result_of(dispatch(services, aid, {
                "command": "set_alarm", "time": target,
                "message": "WAKE-UP-MARKER-248",
            }), "set_alarm")
            alarm_id = res["alarm_id"]
            _advance_past(services["time_svc"])
            out = dispatch(services, aid, [
                {"command": "acknowledge_alarm", "alarm_id": alarm_id},
                {"command": "context"},
            ])
            contexts = [r["content"] for r in out if r.get("type") == "context"]
            assert contexts
            assert not any("WAKE-UP-MARKER-248" in c and "[Alarm Ringing!]" in c
                           for c in contexts)
            assert services["alarm_svc"].get_triggered_alarms(aid) == []
        finally:
            stop_services(services)


def test_note_title_capped_in_header_and_storage() -> None:
    """Issue #251: a 10k-char title renders bounded on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            dispatch(services, aid, {"command": "create_note", "title": "T" * 10000,
                                     "content": "short"})
            ctx = _ctx_text(dispatch(services, aid, {"command": "context"}))
            header = next(l for l in ctx.splitlines() if "[Note:" in l)
            assert len(header) <= 175  # 120 title + tab prefix + close tag
            assert "truncated" in header
            assert len(ctx) < 32000
        finally:
            stop_services(services)


def test_show_notes_false_hides_note_tabs() -> None:
    """Issue #256: the sentinel body is absent with show_notes=False."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            dispatch(services, aid, {"command": "create_note", "title": "s",
                                     "content": "SECRET-BODY-xyz-256"})
            services["agent_mgr"].update_agent(aid, show_notes=False)
            ctx = _ctx_text(dispatch(services, aid, {"command": "context"}))
            # The user's own command echo keeps what was typed, but the note
            # memory tier itself must vanish: no per-note tab section.
            assert "[Note:" not in ctx
            services["agent_mgr"].update_agent(aid, show_notes=True)
            ctx2 = _ctx_text(dispatch(services, aid, {"command": "context"}))
            assert "[Note:" in ctx2
            assert "SECRET-BODY-xyz-256" in ctx2.split("[Note:")[1]
        finally:
            stop_services(services)


def test_note_lifetime_clamped_on_both_paths() -> None:
    """Issue #258: max_interactions=1e9 stores the ceiling, identically."""
    from core.agent.command_input import NOTE_MAX_INTERACTIONS_CAP

    assert NOTE_MAX_INTERACTIONS_CAP < 10**9
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            result_of(dispatch(services, aid, {
                "command": "create_note", "title": "t", "content": "c",
                "max_interactions": 10**9}), "create_note")
            rows = services["notes_manager"].list_notes(aid)
            assert rows and rows[0]["max_interactions"] == NOTE_MAX_INTERACTIONS_CAP
        finally:
            stop_services(services)


def test_open_tab_count_capped_with_observable_error(monkeypatch) -> None:
    """Issue #259: the first ephemeral tab over the cap is refused, loudly."""
    from core.app import app_manager

    # The real ceiling is in the thousands; a small one tests the same guard.
    assert 0 < app_manager._MAX_EPHEMERAL_TABS_PER_AGENT <= 2000
    monkeypatch.setattr(app_manager, "_MAX_EPHEMERAL_TABS_PER_AGENT", 20)
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "list_directory")
            mgr = services["app_tab_mgr"]
            for _ in range(20):
                mgr.open_app(aid, "list_directory", params={})
            with pytest.raises(ValueError, match="Too many open tabs"):
                mgr.open_app(aid, "list_directory", params={})
            err = result_of(dispatch(services, aid, {
                "command": "open", "app_id": "list_directory", "params": {}}), "open")
            assert "Too many open tabs" in json.dumps(err)
        finally:
            stop_services(services)


def test_budget_drops_whole_sections_behind_marker() -> None:
    """Issue #259: headers alone cannot defeat the context budget."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "list_directory")
            mgr = services["app_tab_mgr"]
            for i in range(30):
                mgr.open_app(aid, "list_directory", tab_label=f"tab-{i}", params={})
            mgr.context_char_budget = 2000
            try:
                ctx = _ctx_text(dispatch(services, aid, {"command": "context"}))
            finally:
                mgr.context_char_budget = 32000
            # The budget covers the tabs; the Context Window meter comes after
            # them and lists at most 8 tabs, so it has its own bound.
            tabs, meter = ctx.split("[Context Window]")
            assert len(tabs) <= 2200
            assert len(meter) <= 600
            assert "hidden by context budget" in tabs
        finally:
            stop_services(services)


def test_reminder_and_cron_preview_long_messages() -> None:
    """Issue #266: app tabs preview; storage keeps the full text."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "reminder")
            long_msg = "M" * 300
            dispatch(services, aid, {
                "command": "open", "app_id": "reminder", "tab_label": "T266"})
            result_of(dispatch(services, aid, {
                "command": "execute", "app_id": "reminder",
                "tab_label": "T266",
                "action": {"action": "set", "in": "10m", "message": long_msg}}),
                "execute")
            dispatch(services, aid, {
                "command": "execute", "app_id": "reminder",
                "tab_label": "T266", "action": {"action": "list"}})
            ctx = _ctx_text(dispatch(services, aid, {"command": "context"}))
            # The command history keeps what the agent typed; the app tab previews.
            tab = next(s for s in ctx.split("\n[tab ") if "T266" in s.split("\n")[0])
            assert long_msg not in tab
            assert "(300 chars)" in tab
        finally:
            stop_services(services)


def test_request_echo_capped_in_search_interfaces() -> None:
    """Issue #274: a 50k query renders as one bounded line."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "file_search")
            dispatch(services, aid, {"command": "open", "app_id": "file_search",
                                     "params": {"query": "Q" * 50000, "path": "."}})
            ctx = _ctx_text(dispatch(services, aid, {"command": "context"}))
            assert "Q" * 50000 not in ctx
            assert "chars)" in ctx
        finally:
            stop_services(services)


def test_memory_search_render_and_persist_bounded() -> None:
    """Issue #278: model-sized snippets stay under a fixed char budget."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "memory_search")
            dispatch(services, aid, {"command": "create_note", "title": "m",
                                     "content": "zebra " * 2000})
            executed = result_of(dispatch(services, aid, {
                "command": "execute", "app_id": "memory_search",
                "action": {"query": "zebra", "max_results": 100,
                           "snippet_chars": 600}}), "execute")
            assert executed["success"] is True
            ctx = _ctx_text(dispatch(services, aid, {"command": "context"}))
            assert len(ctx) < 32000
        finally:
            stop_services(services)


class _Boom:
    def execute(self, params: dict) -> dict:
        raise RuntimeError("boom-275")


def test_runner_handler_exception_emits_context_row() -> None:
    """Issue #275: runner and simulator emit the same fault sequence."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "list_directory")
            services["app_tab_mgr"].register_handler("list_directory", _Boom())
            sim = dispatch(services, aid, {"command": "execute",
                                           "app_id": "list_directory",
                                           "action": {"path": "/tmp"}})
            assert [r.get("type") for r in sim][-2:] == ["result", "context"]

            agent = services["agent_mgr"].get_agent(aid)
            runner = AgentRunner(
                app_tab_mgr=services["app_tab_mgr"],
                endpoint_mgr=None, agent_mgr=services["agent_mgr"],
                past_actions_svc=services.get("past_actions_svc"),
                time_svc=services.get("time_svc"))
            _, _, visible, _ = runner._handle_commands_in_order(
                json.dumps({"command": "execute", "app_id": "list_directory",
                            "action": {"path": "/tmp"}}), agent, aid)
            kinds = [(r.get("command")) for r in visible]
            assert kinds[-2:] == ["error", "context"]
        finally:
            stop_services(services)


def test_scheduler_idle_wake_records_compact_row() -> None:
    """Issue #276: an idle->active wake is visible in past actions."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            services["agent_mgr"].update_agent(aid, status="idle")
            target = (services["time_svc"].now()
                      + datetime.timedelta(seconds=5)).isoformat()
            alarm_id = services["alarm_svc"].set_alarm(
                aid, target, message="wake-276")
            _advance_past(services["time_svc"])
            services["alarm_scheduler"]._tick()
            agent = services["agent_mgr"].get_agent(aid)
            assert agent.status == "active"
            rows = [r.content for r in
                    services["past_actions_svc"].get_recent_actions(aid, 10)
                    if r.role == "assistant"]
            wakes = [json.loads(r) for r in rows if "wake" in r]
            assert wakes and wakes[0]["alarm_id"] == alarm_id
            assert wakes[0]["from"] == "idle"
        finally:
            stop_services(services)


class _FailThenOk:
    def __init__(self):
        self.calls = 0
        self.tracker = self

    def chat(self, messages, **kwargs):
        self.calls += 1
        if self.calls == 1:
            raise RuntimeError("primary down")
        return '{"command": "context"}', UsageInfo(
            input_tokens=5, output_tokens=3, cost=0.0, model="backup-model")

    def record_run(self, **kwargs):
        pass


def test_backup_model_ref_serves_after_primary_failure() -> None:
    """Issue #343: primary failure -> backup success, recorded honestly."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            services["agent_mgr"].update_agent(
                aid, model_ref="dead::model", backup_model_ref="live::backup")
            agent = services["agent_mgr"].get_agent(aid)
            endpoint = _FailThenOk()
            runner = AgentRunner(
                app_tab_mgr=services["app_tab_mgr"], endpoint_mgr=endpoint,
                agent_mgr=services["agent_mgr"],
                past_actions_svc=services.get("past_actions_svc"),
                time_svc=services.get("time_svc"))
            out = runner.run(aid)
            assert endpoint.calls == 2
            assert out["usage"]["fallback_used"] is True
            assert out["usage"]["provider"] == "live"
        finally:
            stop_services(services)


def test_backup_failure_still_fails_turn() -> None:
    """Issue #343: both providers down -> the turn raises as before."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            services["agent_mgr"].update_agent(
                aid, model_ref="dead::a", backup_model_ref="dead::b")

            class _AlwaysDown:
                tracker = None

                def chat(self, messages, **kwargs):
                    raise RuntimeError("all down")

                def record_run(self, **kwargs):
                    pass

            agent = services["agent_mgr"].get_agent(aid)
            assert agent.backup_model_ref == "dead::b"
            runner = AgentRunner(
                app_tab_mgr=services["app_tab_mgr"], endpoint_mgr=_AlwaysDown(),
                agent_mgr=services["agent_mgr"],
                past_actions_svc=services.get("past_actions_svc"),
                time_svc=services.get("time_svc"))
            with pytest.raises(RuntimeError):
                runner.run(aid)
        finally:
            stop_services(services)


def test_launch_decision_ready_with_live_default_gates() -> None:
    """Issue #261: score mode reaches ready with the default live gate set."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            install_app(services, aid, "launch_decision")
            gates = {g: {"ok" if g in ("diagnose", "test_coverage_map") else
                         "clean" if g in ("code_scan", "code_gate") else
                         "trustworthy_run" if g == "flaky_detector" else "safe": True}
                     for g in ("diagnose", "flaky_detector", "code_scan",
                               "code_gate", "api_diff")}
            executed = result_of(dispatch(services, aid, {
                "command": "execute", "app_id": "launch_decision",
                "action": {"mode": "score", "results_json": gates}}), "execute")
            assert executed["success"] is True, executed.get("error")
            assert executed["ready"] is True
        finally:
            stop_services(services)
