"""Connecting from another device, and seeing what agents did."""

from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app_check import install_app, make_services, stop_services
from api_service import net
from api_service.agent_runs import AgentRunRegistry, RunRecordStore, keep_run_events
from api_service.run_events import RunEventLog


def test_wildcard_bind_address_is_replaced(monkeypatch) -> None:
    monkeypatch.setattr(net, "lan_addresses", lambda: ["192.168.1.20", "10.0.0.5"])
    assert net.reachable_hosts("0.0.0.0") == ["192.168.1.20", "10.0.0.5"]
    assert net.reachable_hosts("backend.home") == ["backend.home"]
    assert ("Other devices", "http://192.168.1.20:4464") in net.connect_hints("0.0.0.0", 4464)
    assert "not reachable" in net.connect_hints("127.0.0.1", 4464)[1][1]
    monkeypatch.setattr(net, "lan_addresses", lambda: [])
    assert net.reachable_hosts("0.0.0.0") == ["localhost"]


def test_run_history_and_events_survive_a_restart() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            store = RunRecordStore(services["svc"])
            registry, log = AgentRunRegistry(store=store), RunEventLog()
            run = registry.create(agent_id=aid, goal="look around")
            for text in ("I should ", "check the mail."):
                log.append(run.run_id, aid, "reasoning_delta", {"text": text})
            log.append(run.run_id, aid, "run_ended", {"status": "completed"})
            registry.finish(run.run_id, "completed", summary={"turn_count": 1})
            keep_run_events(registry, log, run)

            restarted = AgentRunRegistry(store=RunRecordStore(services["svc"]))
            assert [r.run_id for r in restarted.history(aid)] == [run.run_id]
            kept = restarted.kept_events(run.run_id)
            assert [e["type"] for e in kept] == ["reasoning_delta", "run_ended"]
            assert kept[0]["data"]["text"] == "I should check the mail."
        finally:
            stop_services(services)


def test_player_writes_and_is_answered() -> None:
    from api_service.routers import apps_router
    from app_check import dispatch

    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            kw = {k: services[k] for k in ("agent_mgr", "agent_app_mgr", "app_tab_mgr")}

            def player(action, params):
                return asyncio.run(apps_router.run_player_action(
                    app_id="agent_mail", action=action,
                    payload={"params": params}, _="tester", **kw))

            with pytest.raises(HTTPException) as refused:
                player("send", {"to": aid, "subject": "hi", "body": "there"})
            assert refused.value.status_code == 409

            install_app(services, aid, "agent_mail")
            assert player("send", {"to": aid, "subject": "hi", "body": "there"})["success"]
            dispatch(services, aid, {"command": "execute", "app_id": "agent_mail",
                     "action": {"op": "send", "to": "player", "subject": "re", "body": "yes"}})
            inbox = player("inbox", {})["messages"]
            assert [(m["from"], m["body"]) for m in inbox] == [(aid, "yes")]
            assert [m["body"] for m in player("sent", {})["messages"]] == ["there"]
            # Once the player has seen it, the agent may say the same again.
            dispatch(services, aid, {"command": "execute", "app_id": "agent_mail",
                     "action": {"op": "send", "to": "player", "subject": "re", "body": "yes"}})
            assert len(player("inbox", {})["messages"]) == 2
        finally:
            stop_services(services)


def test_a_provider_marked_streaming_is_asked_to_stream(monkeypatch) -> None:
    import httpx
    from endpoint.database import ProviderRecord
    from endpoint.providers import DEFAULT_BODY_TEMPLATE, HttpProvider, Message

    asked = []

    def answer(request):
        asked.append(json.loads(request.content))
        chunk = {"choices": [{"delta": {"reasoning_content": "hm", "content": "ok"}}]}
        return httpx.Response(200, text=f"data: {json.dumps(chunk)}\n\n")

    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda *a, **k: real(
        *a, **{**k, "transport": httpx.MockTransport(answer)}))
    record = ProviderRecord(
        name="p", base_url="http://localhost:9", endpoint_path="/chat/completions",
        body_template=DEFAULT_BODY_TEMPLATE, is_streaming=True)
    seen = []
    HttpProvider(record).chat([Message(role="user", content="hi")], "m",
                              on_delta=lambda kind, text: seen.append(kind))
    assert asked[0]["stream"] is True
    assert seen == ["reasoning", "content"]
