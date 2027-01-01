"""Q09: durable run records (``api_runs``) for the in-process run registry.

The registry is in-memory, so before this improvement a SIGKILL made the
in-flight run vanish (GET /runs/<id> -> 404, no row, no error marker). These
tests pin the store behaviour: lifecycle mirroring, orphan marking at startup,
lookup fallback after a "restart", and the bounded table.

The temp dir lives under the repo's ``scratch/`` (ext4) instead of ``tmp_path``:
sqlite ``executescript`` fails with "disk I/O error" on this box's tmpfs /tmp.
"""

import shutil
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api_service.agent_runs import (
    RUN_RECORD_INTERRUPTED,
    AgentRunRegistry,
    RunRecordStore,
)
from api_service.auth import get_current_user, require_agent_scope
from api_service.routers import agents_router
from secure_db_service.service import SecureDbService

SCRATCH = Path(__file__).resolve().parent.parent / "scratch"


@pytest.fixture()
def db_dir():
    SCRATCH.mkdir(exist_ok=True)
    path = Path(tempfile.mkdtemp(prefix="q09-run-store-", dir=SCRATCH))
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def _store(db_dir, max_records=500):
    svc = SecureDbService(db_path=db_dir / "runs.db", use_encryption=False)
    return RunRecordStore(svc, max_records=max_records)


def test_registry_mirrors_the_run_lifecycle_to_the_store(db_dir):
    store = _store(db_dir)
    registry = AgentRunRegistry(store=store)

    run = registry.create("agent-1", "do the thing")
    stored = store.get(run.run_id)
    assert stored is not None and stored.status == "running"

    registry.finish(run.run_id, "completed", summary={"turn_count": 3})
    stored = store.get(run.run_id)
    assert stored.status == "completed"
    assert stored.summary == {"turn_count": 3}


def test_mark_interrupted_marks_only_running_rows(db_dir):
    store = _store(db_dir)
    registry = AgentRunRegistry(store=store)
    running = registry.create("agent-1", "killed mid-flight")
    done = registry.create("agent-1", "finished")
    registry.finish(done.run_id, "completed")

    assert store.mark_interrupted() == 1
    interrupted = store.get(running.run_id)
    assert interrupted.status == "interrupted"
    assert interrupted.error == RUN_RECORD_INTERRUPTED
    assert store.get(done.run_id).status == "completed"
    # Idempotent: nothing is left running after the first pass.
    assert store.mark_interrupted() == 0


def test_a_fresh_registry_finds_the_interrupted_run_after_restart(db_dir):
    store = _store(db_dir)
    old = AgentRunRegistry(store=store)
    run = old.create("agent-1", "in flight")
    store.mark_interrupted()  # the "restart"

    fresh = AgentRunRegistry(store=store)
    got = fresh.get(run.run_id, agent_id="agent-1")
    assert got is not None and got.status == "interrupted"
    assert fresh.get(run.run_id, agent_id="another-agent") is None
    assert fresh.latest("agent-1").run_id == run.run_id


def test_store_keeps_the_table_bounded(db_dir):
    store = _store(db_dir, max_records=2)
    registry = AgentRunRegistry(store=store)
    first = registry.create("a", "1")
    registry.create("a", "2")
    third = registry.create("a", "3")

    store.mark_interrupted()
    assert store.get(first.run_id) is None
    assert store.get(third.run_id) is not None


def test_get_run_endpoint_serves_the_interrupted_record_after_restart(db_dir):
    store = _store(db_dir)
    old = AgentRunRegistry(store=store)
    run = old.create("agent-1", "in flight")
    store.mark_interrupted()

    app = FastAPI()
    app.state.agent_run_registry = AgentRunRegistry(store=store)
    app.state.agent_mgr = SimpleNamespace(
        get_agent=lambda agent_id: SimpleNamespace(agent_id=agent_id)
        if agent_id == "agent-1" else None)
    app.include_router(agents_router.router)
    app.dependency_overrides[get_current_user] = lambda: "user"
    app.dependency_overrides[require_agent_scope] = lambda: "user"
    with TestClient(app) as client:
        got = client.get(f"/agents/agent-1/runs/{run.run_id}")
        assert got.status_code == 200
        body = got.json()
        assert body["status"] == "interrupted"
        assert body["error"] == RUN_RECORD_INTERRUPTED
        # Ownership still checked against the persisted row.
        assert client.get(f"/agents/other/runs/{run.run_id}").status_code == 404
        # The cancel endpoint stays memory-only: a dead run is not cancellable.
        assert client.post(f"/agents/agent-1/runs/{run.run_id}/cancel").status_code == 404
