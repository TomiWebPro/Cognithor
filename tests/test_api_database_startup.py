"""API startup and on-disk database format regression tests."""

import logging
import os
import subprocess
import sys
import threading
import sqlite3
from contextlib import asynccontextmanager, closing
from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient

import api_service.database as api_database
from api_service.auth import get_current_user
import log_service.database as log_database
from api_service.main import app, create_app
from api_service.routers.onboarding_router import _generate_qr
from cli_service import server
from secure_db_service import NoCipherDriverError, NoEncryptionKeyError
from secure_db_service import service as db_service

SQLITE_HEADER = b"SQLite format 3\0"


@pytest.fixture
def anyio_backend():
    return "asyncio"


@asynccontextmanager
async def running_client(api):
    async with api.router.lifespan_context(api):
        async with AsyncClient(transport=ASGITransport(app=api), base_url="http://test") as client:
            yield client


@pytest.fixture
def database_paths(tmp_path, monkeypatch):
    main_db = tmp_path / "cognithor.db"
    log_db = tmp_path / "cognithor_logs.db"
    monkeypatch.setattr(server, "DB_PATH", main_db)
    monkeypatch.setattr(api_database, "DB_PATH", main_db)
    monkeypatch.setattr(log_database, "DB_PATH", log_db)
    return main_db, log_db


def test_base_package_import_leaves_database_detection_for_startup():
    subprocess.run(
        [
            sys.executable, "-c",
            "import sys; import api_service.main; assert 'cli_service.server' not in sys.modules",
        ],
        check=True,
        timeout=30,
    )


def test_base_package_can_render_onboarding_qr():
    assert _generate_qr("cognithor-passkey").startswith(b"\x89PNG\r\n\x1a\n")


@pytest.mark.anyio
async def test_factory_accepts_an_injected_lifespan(database_paths):
    calls = []

    @asynccontextmanager
    async def services(fake_app):
        calls.append(fake_app)
        yield
        calls.append("stopped")

    fake_app = create_app(lifespan=services)
    async with running_client(fake_app) as client:
        assert (await client.get("/health")).status_code == 200
    assert calls == [fake_app, "stopped"]
    assert not any(path.exists() for path in database_paths)


@pytest.mark.anyio
async def test_tab_list_queries_run_on_a_worker():
    loop_thread = threading.get_ident()
    query_threads = []

    def list_open_apps(agent_id):
        query_threads.append(threading.get_ident())
        return [SimpleNamespace(id=agent_id, app_id="notes", tab_label="Notes", is_persistent=True)]

    @asynccontextmanager
    async def services(fake_app):
        fake_app.state.config_mgr = SimpleNamespace()
        fake_app.state.app_tab_mgr = SimpleNamespace(list_open_apps=list_open_apps)
        yield

    fake_app = create_app(lifespan=services)
    fake_app.dependency_overrides[get_current_user] = lambda: "admin"
    async with running_client(fake_app) as client:
        response = await client.get("/agents/agent-1/tabs")

    assert response.status_code == 200
    assert response.json() == [
        {"tab_id": "agent-1", "app_id": "notes", "tab_label": "Notes", "is_persistent": True},
    ]
    assert len(query_threads) == 1
    assert query_threads[0] != loop_thread


@pytest.mark.anyio
async def test_asgi_detection_failure_stops_startup(database_paths, monkeypatch):
    def fail_detection():
        raise SystemExit(2)

    monkeypatch.setattr(server, "detect_db_encryption", fail_detection)
    with pytest.raises(SystemExit) as error:
        async with running_client(app):
            pytest.fail("The API started after detection failed")
    assert error.value.code == 2
    assert not any(path.exists() for path in database_paths)


@pytest.mark.anyio
async def test_unreadable_existing_db_stops_startup(database_paths, monkeypatch):
    main_db, log_db = database_paths
    contents = b"unreadable database" * 256
    main_db.write_bytes(contents)
    monkeypatch.setattr(db_service, "_import_cipher_driver", lambda: None)

    with pytest.raises(RuntimeError, match="Cannot read"):
        async with running_client(app):
            pytest.fail("The API started with an unreadable database")
    assert main_db.read_bytes() == contents
    assert not log_db.exists()


@pytest.mark.anyio
async def test_explicit_encryption_requires_driver(database_paths, monkeypatch):
    monkeypatch.setattr(db_service, "_import_cipher_driver", lambda: None)
    with pytest.raises(NoCipherDriverError):
        async with running_client(create_app(use_encryption=True)):
            pytest.fail("The API started without a SQLCipher driver")
    assert not any(path.exists() for path in database_paths)


@pytest.mark.anyio
async def test_automatic_startup_with_configured_key_requires_driver(database_paths, monkeypatch):
    monkeypatch.setenv("COGNITHOR_DB_KEY", "configured-test-key")
    monkeypatch.setattr(server, "CIPHER_AVAILABLE", False)
    monkeypatch.setattr(db_service, "_import_cipher_driver", lambda: None)
    with pytest.raises(NoCipherDriverError):
        async with running_client(app):
            pytest.fail("The API started in plaintext with a configured database key")
    assert not any(path.exists() for path in database_paths)


@pytest.mark.anyio
async def test_plain_sqlite_module_cannot_satisfy_an_encryption_request(database_paths, monkeypatch):
    monkeypatch.setattr(db_service, "_import_cipher_driver", lambda: sqlite3)
    with pytest.raises(NoCipherDriverError):
        async with running_client(create_app(use_encryption=True)):
            pytest.fail("The API started with a driver lacking SQLCipher capability")
    assert not any(path.exists() for path in database_paths)


@pytest.mark.anyio
async def test_plaintext_restart_and_lifespan_cleanup(database_paths):
    root_handlers = logging.getLogger().handlers.copy()
    plain_app = create_app(use_encryption=False)
    async with running_client(plain_app) as client:
        assert (await client.get("/health")).status_code == 200
        assert plain_app.state.alarm_wake_worker.is_running
    assert not plain_app.state.alarm_wake_worker.is_running
    assert not plain_app.state.alarm_scheduler.is_running
    assert logging.getLogger().handlers == root_handlers
    assert all(path.read_bytes().startswith(SQLITE_HEADER) for path in database_paths)
    async with running_client(app) as client:
        assert (await client.get("/health")).status_code == 200
        assert app.state.config_mgr._svc.use_encryption is False


@pytest.mark.anyio
async def test_sqlcipher_encrypted_startup_restart_and_refusal(database_paths, monkeypatch):
    if db_service._import_cipher_driver() is None:
        if os.environ.get("COGNITHOR_REQUIRE_SQLCIPHER") == "1":
            pytest.fail("SQLCipher is required in this CI job")
        pytest.skip("SQLCipher is not installed")
    monkeypatch.setenv("COGNITHOR_DB_KEY", "integration-test-key")
    encrypted_app = create_app(use_encryption=True)
    async with running_client(encrypted_app) as client:
        assert (await client.get("/health")).status_code == 200
        encrypted_app.state.config_mgr.set_config("test_marker", "restart-check")

    for path in database_paths:
        assert path.stat().st_size > 0
        assert not path.read_bytes().startswith(SQLITE_HEADER)
        with closing(sqlite3.connect(path)) as conn, pytest.raises(sqlite3.DatabaseError):
            conn.execute("SELECT name FROM sqlite_master").fetchall()

    async with running_client(app) as client:
        assert (await client.get("/health")).status_code == 200
        assert app.state.config_mgr._svc.use_encryption
        assert app.state.config_mgr.get_config("test_marker") == "restart-check"

    before = [path.read_bytes() for path in database_paths]
    monkeypatch.setenv("COGNITHOR_DB_KEY", "incorrect-test-key")
    with pytest.raises(RuntimeError, match="Cannot open"):
        async with running_client(app):
            pytest.fail("The API started with an incorrect key")
    assert [path.read_bytes() for path in database_paths] == before

    monkeypatch.delenv("COGNITHOR_DB_KEY")
    monkeypatch.setattr("secure_db_service.key_manager.get_key", lambda *_: None)
    with pytest.raises(NoEncryptionKeyError):
        async with running_client(create_app(use_encryption=True)):
            pytest.fail("The API started without an encryption key")
    assert [path.read_bytes() for path in database_paths] == before
