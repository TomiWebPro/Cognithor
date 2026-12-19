"""Issue #342: a due alarm wakes exactly one bounded agent run.

The scheduler used to only flip ``triggered`` (and maybe idle->active) — no run
ever started. Now ``_tick`` hands the fired alarm to a durable outbox keyed by
``(agent_id, alarm_id)``; a single worker drains it through the same
``run_alarm_wake`` -> ``build_agent_runner``/``run_loop`` path the REST API
uses. Everything below is offline: scripted endpoint, temp DBs, no network.
"""

from __future__ import annotations

import datetime
import json
import logging
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from api_service.agent_runs import run_alarm_wake
from api_service.alarm_wake import (
    COMPLETED, PENDING, SKIPPED, AlarmWakeQueue, AlarmWakeWorker, wake_detail,
)
from app_check import make_services, stop_services
from core.time.scheduler import AlarmScheduler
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


class _FakeEndpoint:
    """Scripted provider gateway; one reply per ``chat()`` call."""

    def __init__(self, responses=()):
        self.responses = list(responses)
        self.prompts: list[str] = []
        self.calls = 0
        self.tracker = self  # not introspectable -> provider_available is lenient

    def chat(self, messages, **kwargs):
        self.calls += 1
        self.prompts.append(messages[-1].content)
        if not self.responses:
            raise AssertionError("unexpected extra model call")
        item = self.responses.pop(0)
        return item, UsageInfo(
            input_tokens=9, output_tokens=4, cost=0.0001, model="fake-model")

    def record_run(self, **kwargs):
        pass


def _state(services: dict, endpoint) -> SimpleNamespace:
    return SimpleNamespace(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=endpoint,
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services["past_actions_svc"],
        notes_manager=services["notes_manager"],
        diary_svc=services["diary_svc"],
        alarm_svc=services["alarm_svc"],
        agent_app_mgr=services["agent_app_mgr"],
        time_svc=services["time_svc"],
    )


def _queue_and_worker(services: dict, endpoint):
    queue = AlarmWakeQueue(services["svc"])
    worker = AlarmWakeWorker(queue, lambda item: run_alarm_wake(
        _state(services, endpoint), item), poll_interval=0.01)
    return queue, worker


def _due_alarm(services: dict, agent_id: str, message: str) -> tuple[str, AlarmScheduler, AlarmWakeQueue]:
    services["alarm_scheduler"].stop()  # only the test drives ticks
    time_svc, alarm_svc = services["time_svc"], services["alarm_svc"]
    now = time_svc.now()
    alarm_id = alarm_svc.set_alarm(
        agent_id, (now + datetime.timedelta(seconds=1)).isoformat(),
        message=message)
    assert alarm_id is not None
    time_svc.set_config(
        agent_epoch=(now + datetime.timedelta(seconds=2)).isoformat())
    queue = AlarmWakeQueue(services["svc"])
    scheduler = AlarmScheduler(
        svc=services["svc"], time_svc=time_svc,
        agent_mgr=services["agent_mgr"], interval=0.05,
        on_alarm=queue.enqueue,
    )
    return alarm_id, scheduler, queue


def test_due_alarm_queues_one_run_and_runner_sees_ringing_context() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            message = "wake up and inspect the report"
            alarm_id, scheduler, queue = _due_alarm(services, aid, message)
            scheduler._tick()

            assert queue.count() == 1
            assert queue.status_of(aid, alarm_id) == PENDING
            # Issue #301: the tick wakes (marker + queue) but does not consume
            # the ring — the alarm stays pending until the wake run fires it.
            row = services["svc"].query_one(
                "SELECT scheduler_woken FROM agent_alarms WHERE id = ?", (alarm_id,))
            assert row is not None and row["scheduler_woken"] == 1
            pending = [a["id"] for a in services["alarm_svc"].get_pending_alarms(aid)]
            assert alarm_id in pending

            endpoint = _FakeEndpoint(["Alarm handled."])
            worker = AlarmWakeWorker(
                queue, lambda item: run_alarm_wake(_state(services, endpoint), item))

            assert worker.run_once() == COMPLETED
            assert endpoint.calls == 1
            prompt = endpoint.prompts[0]
            assert "[Alarm Ringing!]" in prompt
            assert message in prompt
            assert alarm_id in prompt
            # The wake prompt replaces the run system prompt: it must keep
            # the JSON command protocol block or the model answers in XML.
            assert "JSON command" in prompt
            assert "never XML" in prompt
            assert queue.status_of(aid, alarm_id) == COMPLETED
            # The hint counters exist only in the wake summary the worker
            # receives - the outbox detail is their only durable home.
            detail = queue.detail_of(aid, alarm_id)
            assert detail.startswith("turns=1 ")
            assert json.loads(detail.split("hints=", 1)[1]) == {
                "protocol_repair": 0, "repeat": 0, "wrap_up": 0}
        finally:
            stop_services(services)


def test_wake_caps_are_env_overridable(monkeypatch) -> None:
    from api_service import agent_runs

    assert agent_runs.alarm_wake_max_tokens() == 131072
    assert agent_runs.alarm_wake_max_seconds() == 180.0
    assert agent_runs.alarm_wake_max_turns() == 5
    monkeypatch.setenv("COGNITHOR_ALARM_WAKE_MAX_TOKENS", "65536")
    monkeypatch.setenv("COGNITHOR_ALARM_WAKE_MAX_SECONDS", "60")
    monkeypatch.setenv("COGNITHOR_ALARM_WAKE_MAX_TURNS", "5")
    assert agent_runs.alarm_wake_max_tokens() == 65536
    assert agent_runs.alarm_wake_max_seconds() == 60.0
    assert agent_runs.alarm_wake_max_turns() == 5
    monkeypatch.setenv("COGNITHOR_ALARM_WAKE_MAX_TOKENS", "junk")
    monkeypatch.setenv("COGNITHOR_ALARM_WAKE_MAX_SECONDS", "junk")
    monkeypatch.setenv("COGNITHOR_ALARM_WAKE_MAX_TURNS", "junk")
    assert agent_runs.alarm_wake_max_tokens() == 131072
    assert agent_runs.alarm_wake_max_seconds() == 180.0
    assert agent_runs.alarm_wake_max_turns() == 5
    # An outrageous value stays bounded (a wake is a reaction, not a workload).
    monkeypatch.setenv("COGNITHOR_ALARM_WAKE_MAX_TURNS", "1000")
    assert agent_runs.alarm_wake_max_turns() == 20
    monkeypatch.setenv("COGNITHOR_ALARM_WAKE_MAX_TURNS", "0")
    assert agent_runs.alarm_wake_max_turns() == 1


def test_duplicate_ticks_and_repeated_enqueue_do_not_duplicate() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            alarm_id, scheduler, queue = _due_alarm(services, aid, "dupe guard")
            scheduler._tick()
            scheduler._tick()
            scheduler._tick()
            assert queue.count() == 1

            alarm = {
                "id": alarm_id, "agent_id": aid, "alarm_time": "2026-01-01T00:00:00+00:00",
                "time_type": "agent", "message": "dupe guard",
            }
            assert queue.enqueue(alarm) is False
            assert queue.enqueue(alarm) is False
            assert queue.count() == 1
        finally:
            stop_services(services)


def test_paused_and_absent_agents_are_skipped_without_a_model_call() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["agent_mgr"].update_agent(aid, status="paused")
            paused_id, paused_sched, paused_queue = _due_alarm(
                services, aid, "paused reminder")
            paused_sched._tick()

            endpoint = _FakeEndpoint()
            worker = AlarmWakeWorker(
                paused_queue,
                lambda item: run_alarm_wake(_state(services, endpoint), item))
            assert worker.run_once() == SKIPPED
            assert endpoint.calls == 0
            assert paused_queue.detail_of(aid, paused_id) == "agent paused"

            ghost_id = services["alarm_svc"].set_alarm(
                "ghost-agent",
                (services["time_svc"].now() + datetime.timedelta(seconds=1)).isoformat(),
                message="nobody home")
            queue = AlarmWakeQueue(services["svc"])
            scheduler = AlarmScheduler(
                svc=services["svc"], time_svc=services["time_svc"],
                agent_mgr=services["agent_mgr"], interval=0.05,
                on_alarm=queue.enqueue)
            services["time_svc"].set_config(
                agent_epoch=(services["time_svc"].now()
                             + datetime.timedelta(seconds=2)).isoformat())
            scheduler._tick()

            ghost_worker = AlarmWakeWorker(
                queue, lambda item: run_alarm_wake(_state(services, endpoint), item))
            assert ghost_worker.run_once() == SKIPPED
            assert endpoint.calls == 0
            assert queue.detail_of("ghost-agent", ghost_id) == "agent not found"
        finally:
            stop_services(services)


def test_no_provider_is_a_soft_skip_and_scheduler_survives() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            no_provider = SimpleNamespace(tracker=SimpleNamespace(
                get_active_provider=lambda: None,
                list_providers=lambda: [],
            ))
            state = _state(services, no_provider)
            alarm_id, scheduler, queue = _due_alarm(services, aid, "no provider")
            scheduler._tick()

            worker = AlarmWakeWorker(queue, lambda item: run_alarm_wake(state, item))
            assert worker.run_once() == SKIPPED
            assert queue.detail_of(aid, alarm_id) == "no provider"

            # The scheduler loop is unaffected and still fires later alarms.
            second_id = services["alarm_svc"].set_alarm(
                aid,
                (services["time_svc"].now() + datetime.timedelta(seconds=1)).isoformat(),
                message="still alive")
            services["time_svc"].set_config(
                agent_epoch=(services["time_svc"].now()
                             + datetime.timedelta(seconds=2)).isoformat())
            scheduler._tick()
            assert queue.status_of(aid, second_id) == PENDING
        finally:
            stop_services(services)


def test_enqueue_callback_failure_and_run_failure_are_soft() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            now = services["time_svc"].now()
            alarm_id = services["alarm_svc"].set_alarm(
                aid, (now + datetime.timedelta(seconds=1)).isoformat(),
                message="callback blows up")
            services["time_svc"].set_config(
                agent_epoch=(now + datetime.timedelta(seconds=2)).isoformat())

            def _boom(_alarm):
                raise RuntimeError("queue unavailable")

            scheduler = AlarmScheduler(
                svc=services["svc"], time_svc=services["time_svc"],
                agent_mgr=services["agent_mgr"], interval=0.05,
                on_alarm=_boom)
            scheduler._tick()  # must not raise
            # Issue #301: the ring stays pending after the tick; only the
            # wake marker is claimed even when the enqueue callback blows up.
            assert alarm_id not in [
                a["id"] for a in services["alarm_svc"].get_triggered_alarms(aid)]

            queue, _ = _queue_and_worker(services, _FakeEndpoint())
            queue.enqueue({"id": alarm_id, "agent_id": aid, "message": "x"})

            def _explode(_item):
                raise RuntimeError("provider down")

            worker = AlarmWakeWorker(queue, _explode)
            assert worker.run_once() == "failed"
            detail = queue.detail_of(aid, alarm_id)
            assert detail and "provider down" in detail
            assert worker.run_once() is None  # failed rows are not retried here
        finally:
            stop_services(services)


def test_wake_detail_appends_hint_counters() -> None:
    detail = wake_detail({
        "status": "completed", "turn_count": 2,
        "hints": {"protocol_repair": 0, "wrap_up": 1, "repeat": 0},
    })
    assert detail == 'turns=2 hints={"protocol_repair":0,"repeat":0,"wrap_up":1}'


def test_wake_detail_without_hints_keeps_the_old_shape() -> None:
    assert wake_detail({"status": "max_turns", "turn_count": 5}) == "turns=5"


def test_wake_detail_reason_wins_over_turns_and_hints() -> None:
    assert wake_detail({
        "status": "skipped", "reason": "agent paused",
        "turn_count": 0, "hints": {"protocol_repair": 1},
    }) == "agent paused"
