"""Regression: only the admin/operator may mutate shared providers (#339).

Before the fix ``PUT /providers/{name}`` was gated only by ``get_current_user``
and built the new record from a caller-chosen ``base_url`` plus an omitted
``api_key`` that silently fell back to ``existing.api_key``.  Any JWT holder
could therefore repoint the gateway and have the next chat replay the stored
bearer to their origin.

The fix promotes the seeded ``admin`` account to ``is_admin`` and puts every
mutating provider route (create/update/delete/test) behind ``require_admin``.
Reads stay auth-only (keys are redacted).  Observation smoke, no network: real
routes on a temp DB via ``TestClient`` with real JWTs; we READ the stored
provider row after each call.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api_service.auth import create_access_token
from api_service.database import ApiConfigManager
from api_service.routers import providers_router
from endpoint import EndpointManager, ProviderRecord
from endpoint.database import Tracker

ADMIN = "admin"
OTHER = "low-privilege-user"
NAME = "victim"
ORIGINAL_URL = "https://original.invalid"
ATTACKER_URL = "https://attacker.invalid"
ADMIN_URL = "https://operator.invalid"
SECRET = "SUPERSECRET339"


class _NullLog:
    def error(self, *args, **kwargs):
        pass

    def info(self, *args, **kwargs):
        pass

    def warning(self, *args, **kwargs):
        pass

    def notify(self, *args, **kwargs):
        pass

    def log_exception(self, *args, **kwargs):
        pass

    def normal_operation(self, *args, **kwargs):
        pass


def _set_auth(client: TestClient, config_mgr: ApiConfigManager, username: str) -> None:
    token = create_access_token(
        {"sub": username},
        config_mgr,
        token_version=config_mgr.get_token_version(username),
    )
    client.headers["Authorization"] = f"Bearer {token}"


@pytest.fixture()
def env(tmp_path):
    config_mgr = ApiConfigManager(
        db_path=tmp_path / "api.db",
        use_encryption=False,
        service_name="cognithor-test",
        key_name="test_key",
    )
    assert config_mgr.create_user(OTHER, "Otherpass1") is True

    log = _NullLog()
    tracker = Tracker(svc=config_mgr._svc, log_service=log)
    endpoint_mgr = EndpointManager(
        tracker=tracker, log_service=log, settings=object()
    )
    endpoint_mgr.register_provider(
        ProviderRecord(
            name=NAME,
            api_key=SECRET,
            base_url=ORIGINAL_URL,
            endpoint_path="/chat/completions",
        )
    )

    app = FastAPI()
    app.state.config_mgr = config_mgr
    app.state.endpoint_mgr = endpoint_mgr
    app.include_router(providers_router.router)
    return TestClient(app), config_mgr, endpoint_mgr


def test_roles_are_admin_vs_ordinary_user(env):
    _, config_mgr, _ = env
    assert config_mgr.is_admin(ADMIN) is True
    assert config_mgr.is_admin(OTHER) is False


def test_low_privilege_put_is_403_and_leaves_url_and_key_untouched(env):
    client, config_mgr, endpoint_mgr = env

    _set_auth(client, config_mgr, OTHER)
    response = client.put(f"/providers/{NAME}", json={"base_url": ATTACKER_URL})
    assert response.status_code == 403

    stored = endpoint_mgr.tracker.get_provider(NAME)
    assert stored.base_url == ORIGINAL_URL  # never repointed
    assert stored.api_key == SECRET         # key never replayed to a new host
    assert endpoint_mgr._instances.get(NAME) is None  # cached client untouched


def test_low_privilege_cannot_create_delete_or_test_providers(env):
    client, config_mgr, endpoint_mgr = env

    _set_auth(client, config_mgr, OTHER)
    assert client.post(
        "/providers",
        json={"name": "attacker", "base_url": ATTACKER_URL, "api_key": "x"},
    ).status_code == 403
    assert endpoint_mgr.tracker.get_provider("attacker") is None

    assert client.delete(f"/providers/{NAME}").status_code == 403
    assert endpoint_mgr.tracker.get_provider(NAME) is not None

    # Gated before the blocking/health-persisting test path runs (no network).
    assert client.post(f"/providers/{NAME}/test", json={}).status_code == 403
    assert client.post(f"/providers/{NAME}/test-model/model-x", json={}).status_code == 403


def test_reads_stay_available_with_redacted_key(env):
    client, config_mgr, _ = env
    _set_auth(client, config_mgr, OTHER)
    body = client.get(f"/providers/{NAME}")
    assert body.status_code == 200
    assert body.json()["api_key"] == providers_router.REDACTED
    assert body.json()["base_url"] == ORIGINAL_URL


def test_admin_update_still_works(env):
    client, config_mgr, endpoint_mgr = env
    _set_auth(client, config_mgr, ADMIN)

    response = client.put(f"/providers/{NAME}", json={"base_url": ADMIN_URL})
    assert response.status_code == 200
    assert response.json()["api_key"] == providers_router.REDACTED

    stored = endpoint_mgr.tracker.get_provider(NAME)
    assert stored.base_url == ADMIN_URL
    assert stored.api_key == SECRET  # authorized operator re-point keeps the key
