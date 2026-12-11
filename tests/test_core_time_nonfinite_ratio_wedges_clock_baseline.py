"""Regression tests for rejecting and recovering from invalid clock ratios."""

from __future__ import annotations

import datetime

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api_service.auth import get_current_user, require_admin
from api_service.routers.time_router import router
from core.time.time_service import TimeService
from secure_db_service import SecureDbService


@pytest.fixture
def clock(tmp_path):
    db = SecureDbService(tmp_path / "clock.db")
    svc = TimeService(db)
    app = FastAPI()
    app.state.time_svc = svc
    app.include_router(router)
    app.dependency_overrides[get_current_user] = lambda: "test-admin"
    app.dependency_overrides[require_admin] = lambda: "test-admin"
    with TestClient(app) as client:
        yield client, svc, db


@pytest.mark.parametrize("ratio", ["Infinity", "NaN", "1e300", "0"])
def test_invalid_ratio_is_rejected_without_partially_updating_clock(clock, ratio):
    client, svc, db = clock
    before = svc.set_config(ratio=2.5)

    response = client.put(
        "/time/config", json={"ratio": ratio, "agent_epoch": "2030-01-01"},
    )

    assert response.status_code == 422
    assert svc.get_config() == TimeService(db).get_config() == before
    assert isinstance(svc.now(), datetime.datetime)


@pytest.mark.parametrize("stored_ratio", ["Infinity", "NaN", "1e300", "not-a-float"])
def test_invalid_persisted_ratio_recovers_on_reload(clock, stored_ratio):
    _client, svc, db = clock
    default_ratio = svc.get_ratio()
    db.execute("INSERT INTO time_config (key, value) VALUES (?, ?)", ("ratio", stored_ratio))

    restarted = TimeService(db)
    assert restarted.get_ratio() == default_ratio
    assert isinstance(restarted.now(), datetime.datetime)


def test_positive_ratio_persists_across_reload(clock):
    client, svc, db = clock
    response = client.put("/time/config", json={"ratio": "2.5"})

    assert response.status_code == 200
    assert response.json()["ratio"] == svc.get_ratio() == TimeService(db).get_ratio() == 2.5
    assert isinstance(svc.now(), datetime.datetime)
