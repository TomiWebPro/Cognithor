"""CLI onboarding smoke: real `cmd_init` on a temp DATA_DIR (#346).

Issue #346 notes the externally facing CLI/onboarding paths have no maintained
pytest coverage; sibling `test_346_cli_onboarding_clear_smoke.py` covers
`cmd_clear`. This smoke observes `cli_service.onboarding.cmd_init`
end-to-end against a temp DATA_DIR with real service constructors (no stubbed
DB classes), an operator-supplied `COGNITHOR_DB_KEY`, and no keyring: the
service databases are created, default providers are seeded, the `admin`
user row exists, and nothing is written to the project's real `data/`.
No api_service/core edits; no issue status flips.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import cli_service.onboarding as onboarding


def _readonly_query(db_path: Path, sql: str) -> list[tuple]:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def test_cmd_init_creates_service_dbs_seeds_providers_and_admin(
    tmp_path, monkeypatch, capsys
) -> None:
    data_dir = tmp_path / "data"
    monkeypatch.setattr(onboarding, "DATA_DIR", data_dir)
    monkeypatch.setattr(
        onboarding,
        "DB_FILES",
        [data_dir / "cognithor.db", data_dir / "cognithor_logs.db"],
    )

    import api_service.database as api_db_mod
    import endpoint.database as endpoint_db_mod
    import log_service.database as log_db_mod

    # cmd_init passes no db_path; redirect each service's module-level default.
    monkeypatch.setattr(log_db_mod, "DB_PATH", data_dir / "cognithor_logs.db")
    monkeypatch.setattr(endpoint_db_mod, "DB_PATH", data_dir / "cognithor.db")
    monkeypatch.setattr(api_db_mod, "DB_PATH", data_dir / "cognithor.db")
    # Operator-supplied secret: no keyring access needed.
    monkeypatch.setenv("COGNITHOR_DB_KEY", "ab" * 32)

    onboarding.cmd_init(use_encryption=False, verbose=False)

    out = capsys.readouterr().out
    assert "Initialising all services (plain-text)" in out
    assert "Done" in out

    db_api = data_dir / "cognithor.db"
    db_logs = data_dir / "cognithor_logs.db"
    assert db_api.exists(), "api + endpoint database must be created"
    assert db_logs.exists(), "log database must be created"

    providers = _readonly_query(db_api, "SELECT name FROM providers")
    assert providers, "fresh init must seed default providers"

    users = _readonly_query(db_api, "SELECT username FROM api_users")
    assert ("admin",) in users, "fresh init must create the admin user"

    # Schema for the log service exists even before anything is logged.
    assert _readonly_query(db_logs, "SELECT name FROM sqlite_master WHERE type='table' AND name='log_entries'")
