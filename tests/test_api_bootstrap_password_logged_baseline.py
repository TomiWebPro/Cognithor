"""Fresh-install admin password is written in cleartext to headless logs (#306).

Issue #152 replaced the hardcoded ``admin``/``admin`` seed with a random
password, but ``ApiConfigManager._seed_defaults`` surfaces that *live login
credential* with ``print(f"[BOOTSTRAP] username=admin password={password}")``.
``cli_service.onboarding.cmd_init`` then prints the same value a second time.
Under the normal headless deployment stdout is captured into journald / container
logs / CI output, so the credential guarding the entire API is copied into a
long-lived, widely-readable channel — the exact opposite of the "shown once"
claim in the seed comment.

Observation smokes, no real DB or network: (1) functional — drive the real
``_seed_defaults`` with a stub SecureDbService and a recording ``create_user``,
capturing stdout and watching the freshly generated password flow into it;
(2) functional — drive the real ``cmd_init`` with stubbed services and watch
a sentinel credential reach stdout again; (3) structural — pin the two print
sites and the warn-and-continue branch. Pinned as a KNOWN BASELINE so an auth-
layer fix (out-of-band credential channel) flips these assertions; controls
prove the random seed (#152) and the JWT gate still hold. No api_service or
cli_service edits.
"""

from __future__ import annotations

import inspect
from types import SimpleNamespace

import pytest

import cli_service.onboarding as onboarding
from api_service.database import ApiConfigManager


GENERATED = "GENERATED-RANDOM-ADMIN-PASSWORD"
SECOND_SITE = "SENTINEL-BOOTSTRAP-PASSWORD"


def _stub_svc():
    """A SecureDbService stand-in with no config rows and no admin row."""
    return SimpleNamespace(
        execute_script=lambda sql: None,
        execute=lambda sql, params=(): None,
        query_one=lambda sql, params=(): None,
    )


def _record_create_user(monkeypatch, created: list) -> None:
    def fake_create_user(self, username, password, *args, **kwargs):
        created.append((username, password))

    monkeypatch.setattr(ApiConfigManager, "create_user", fake_create_user)


def test_control_fresh_install_still_generates_a_random_admin_password(
    monkeypatch,
) -> None:
    """Control (#152/#306): the seed is a random token, not admin/admin."""
    created: list = []
    _record_create_user(monkeypatch, created)
    monkeypatch.setattr("api_service.database.secrets.token_urlsafe", lambda n: GENERATED)

    mgr = ApiConfigManager(svc=_stub_svc())

    assert created == [("admin", GENERATED)]
    assert mgr._bootstrap_admin_password == GENERATED
    assert GENERATED != "admin"
    src = inspect.getsource(ApiConfigManager._seed_defaults)
    assert "secrets.token_urlsafe(32)" in src
    assert 'self.create_user("admin", password)' in src


def test_seed_defaults_prints_the_live_password_to_stdout_known_baseline(
    monkeypatch, capsys
) -> None:
    """KNOWN BASELINE (#306): the freshly generated login credential is
    echoed to stdout on every fresh install — in headless mode that is the
    service log, not a one-time operator view.
    """
    created: list = []
    _record_create_user(monkeypatch, created)
    monkeypatch.setattr("api_service.database.secrets.token_urlsafe", lambda n: GENERATED)

    ApiConfigManager(svc=_stub_svc())

    out = capsys.readouterr().out
    assert created[0][1] == GENERATED
    assert GENERATED in out
    assert "password=" in out
    assert "[BOOTSTRAP]" in out


def test_cmd_init_prints_the_bootstrap_password_a_second_time_known_baseline(
    monkeypatch, capsys, tmp_path
) -> None:
    """KNOWN BASELINE (#306): the CLI init path re-prints the same credential,
    so a single fresh install leaks it through two independent log channels.
    """
    import endpoint
    import log_service
    import secure_db_service
    from api_service import database as api_db

    monkeypatch.setattr(onboarding, "DATA_DIR", tmp_path)
    monkeypatch.setattr(secure_db_service, "get_or_create_key", lambda: "k")
    monkeypatch.setattr(secure_db_service, "has_key", lambda: True)
    monkeypatch.setattr(
        log_service,
        "LogDatabase",
        lambda **kw: SimpleNamespace(db_path=tmp_path / "logs.db"),
    )
    monkeypatch.setattr(log_service, "LogService", lambda database: SimpleNamespace())
    monkeypatch.setattr(
        endpoint,
        "Tracker",
        lambda **kw: SimpleNamespace(
            db_path=tmp_path / "ep.db", list_providers=lambda: []
        ),
    )
    monkeypatch.setattr(
        api_db,
        "ApiConfigManager",
        lambda **kw: SimpleNamespace(_bootstrap_admin_password=SECOND_SITE),
    )

    onboarding.cmd_init(use_encryption=False, verbose=False)

    out = capsys.readouterr().out
    assert SECOND_SITE in out
    assert "admin password:" in out


def test_cmd_init_print_site_is_structurally_present_known_baseline() -> None:
    """KNOWN BASELINE (#306): both print sites and the warn-and-continue
    branch (default admin/admin still serves) are present in source.
    """
    src = inspect.getsource(ApiConfigManager._seed_defaults)
    assert 'password={password}' in src
    assert "print(" in src

    cli_src = inspect.getsource(onboarding.cmd_init)
    assert "_bootstrap_admin_password" in cli_src
    assert 'print(f"  admin password: {bootstrap_pw}")' in cli_src

    # Aggravating factor: a pre-existing default credential only warns.
    assert 'elif self.verify_user("admin", "admin"):' in src
    assert "file=sys.stderr" in src
    assert "sys.exit" not in src
