"""core/app/app_manager.py tab-op funnel: same-batch + forged-input gaps.

Both the production ``AgentRunner`` and the simulator funnel handler results
through ``AppTabManager.process_tab_operations`` (agent.md: simulator is the
contract). Sibling files pin single-op batches and the open-command sanitizer;
this file observes the unguarded remainder:

* ``_open_tabs`` and ``_update_tabs`` in the *same* result (update targets a tab
  opened earlier in that batch, and merges rather than replaces params);
* harness-owned keys inside an app-emitted ``_open_tabs`` spec;
* an update spec with no ``tab_label`` matching the unlabeled tab only;
* a real labeled ``execute`` through both dispatch paths reaching that funnel.

Assertions are on stored tab state (labels, ids, params, persistence) — never
on the rendered interface wording. No product code is changed here.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, install_app, make_services, stop_services
from core.agent.runner import AgentRunner
from log_service import DbLogHandler

APP = "list_directory"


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


def _runner(services: dict) -> AgentRunner:
    return AgentRunner(
        app_tab_mgr=services["app_tab_mgr"],
        endpoint_mgr=None,  # command handling never calls the LLM
        agent_mgr=services["agent_mgr"],
        past_actions_svc=services.get("past_actions_svc"),
        notes_manager=services.get("notes_manager"),
        diary_svc=services.get("diary_svc"),
        alarm_svc=services.get("alarm_svc"),
        agent_app_mgr=services.get("agent_app_mgr"),
        time_svc=services.get("time_svc"),
    )


def _work_dir(tmp: Path) -> Path:
    work = tmp / "work"
    work.mkdir()
    (work / "a.txt").write_text("alpha")
    return work


def _params(services: dict, tab_id: str, agent_id: str) -> dict:
    record = services["app_tab_mgr"].get_open_app(tab_id, agent_id=agent_id)
    return json.loads(record.params) if record and record.params else {}


def test_same_batch_open_then_update_merges_params() -> None:
    """Open and update in one result: the update sees the just-opened tab."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = _work_dir(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, APP)
            mgr = services["app_tab_mgr"]
            before = len(mgr.list_open_apps(agent_id))

            # Reverse the key order in the literal: the method reads named keys.
            mgr.process_tab_operations({
                "_update_tabs": [{
                    "app_id": APP, "tab_label": "Batch",
                    "params": {"marker": "v2"},
                }],
                "_open_tabs": [{
                    "app_id": APP, "tab_label": "Batch",
                    "params": {"path": str(work), "marker": "v1"},
                }],
            }, agent_id)

            tabs = [t for t in mgr.list_open_apps(agent_id) if t.tab_label == "Batch"]
            assert len(tabs) == 1
            assert len(mgr.list_open_apps(agent_id)) == before + 1
            assert tabs[0].app_id == APP
            assert tabs[0].is_persistent is False
            params = _params(services, tabs[0].id, agent_id)
            assert params["path"] == str(work)
            assert params["marker"] == "v2"  # merged, not replaced
        finally:
            stop_services(services)


def test_app_emitted_open_strips_forged_params() -> None:
    """A forged harness key in an _open_tabs spec never reaches stored params."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = _work_dir(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, APP)
            mgr = services["app_tab_mgr"]
            mgr.process_tab_operations({
                "_open_tabs": [{
                    "app_id": APP, "tab_label": "Forged",
                    "params": {
                        "path": str(work),
                        "agent_id": "FORGED-AGENT",
                        "_app_config": {"evil": True},
                        "_private": "leak",
                    },
                }],
            }, agent_id)

            tabs = [t for t in mgr.list_open_apps(agent_id) if t.tab_label == "Forged"]
            assert len(tabs) == 1
            params = _params(services, tabs[0].id, agent_id)
            assert params["agent_id"] == agent_id
            assert params["path"] == str(work)
            assert not any(k.startswith("_") for k in params)
        finally:
            stop_services(services)


def test_update_with_absent_label_targets_unlabeled_tab_only() -> None:
    """An update spec without a label matches only a NULL-labeled tab."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = _work_dir(tmp)
        services, agent_id = make_services(tmp)
        try:
            install_app(services, agent_id, APP)
            mgr = services["app_tab_mgr"]
            mgr.process_tab_operations({
                "_open_tabs": [
                    {"app_id": APP, "params": {"path": str(work)}},
                    {"app_id": APP, "tab_label": "Labeled",
                     "params": {"path": str(work)}},
                ],
            }, agent_id)

            mgr.process_tab_operations({
                "_update_tabs": [{"app_id": APP, "params": {"marker": "unlabeled"}}],
            }, agent_id)

            tabs = [t for t in mgr.list_open_apps(agent_id) if t.app_id == APP]
            assert len(tabs) == 2
            unlabeled = next(t for t in tabs if t.tab_label is None)
            labeled = next(t for t in tabs if t.tab_label == "Labeled")
            assert "marker" not in _params(services, labeled.id, agent_id)
            assert _params(services, unlabeled.id, agent_id)["marker"] == "unlabeled"
        finally:
            stop_services(services)


def test_labeled_execute_funnels_same_tab_state_both_paths() -> None:
    """A real labeled execute updates the same stored tab params on both paths."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        work = _work_dir(tmp)
        services, _ = make_services(Path(tmp))
        try:
            observed = {}
            for path in ("sim", "run"):
                agent_id = services["agent_mgr"].create_agent(
                    name=f"funnel-exec-{path}").agent_id
                install_app(services, agent_id, APP)
                # Identical setup on both paths: open a labeled tab first.
                opened = dispatch(services, agent_id, {
                    "command": "open", "app_id": APP, "tab_label": "Ops",
                    "params": {"path": str(work)},
                })
                tab_id = next(r["data"]["tab_id"] for r in opened
                              if r.get("command") == "open")
                payload = {
                    "command": "execute", "app_id": APP, "tab_label": "Ops",
                    "action": {"path": str(work)},
                }
                if path == "sim":
                    dispatch(services, agent_id, payload)
                else:
                    agent = services["agent_mgr"].get_agent(agent_id)
                    _runner(services)._handle_commands_in_order(
                        json.dumps(payload), agent, agent_id)

                record = services["app_tab_mgr"].get_open_app(tab_id, agent_id=agent_id)
                params = json.loads(record.params)
                observed[path] = {
                    "labels": sorted(
                        t.tab_label for t in services["app_tab_mgr"].list_open_apps(agent_id)
                        if t.app_id == APP
                    ),
                    "path": params["path"],
                    "result_names": [e["name"] for e in params["result"]["entries"]],
                    "persistent": record.is_persistent,
                }
            assert observed["sim"] == observed["run"]
        finally:
            stop_services(services)
