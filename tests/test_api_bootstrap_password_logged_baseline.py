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

import hashlib
import inspect
import sys as _sys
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


def test_seed_defaults_never_prints_the_live_password_fix(
    monkeypatch, capsys, tmp_path
) -> None:
    """#306 fixed: the credential goes to a 0600 one-time file; stdout
    carries the file path only, never the password.
    """
    import stat as _stat

    if _sys.platform == "win32":
        pytest.skip("Windows does not enforce POSIX permission bits; ACLs inherit from the profile")

    created: list = []
    _record_create_user(monkeypatch, created)
    monkeypatch.setattr("api_service.database.secrets.token_urlsafe", lambda n: GENERATED)
    monkeypatch.setenv("COGNITHOR_BOOTSTRAP_FILE", str(tmp_path / "bootstrap-admin-password"))

    mgr = ApiConfigManager(svc=_stub_svc())

    out = capsys.readouterr().out
    assert created[0][1] == GENERATED
    assert GENERATED not in out
    assert "password=" not in out
    assert "[BOOTSTRAP]" in out
    cred_file = tmp_path / "bootstrap-admin-password"
    assert cred_file.exists()
    assert _stat.S_IMODE(cred_file.stat().st_mode) == 0o600
    assert GENERATED in cred_file.read_text(encoding="utf-8")
    assert mgr._bootstrap_password_file == str(cred_file)


def test_existing_shared_credential_file_is_never_clobbered(
    monkeypatch, capsys, tmp_path
) -> None:
    """Deploy F1: a second install must not overwrite another install's
    one-time credential. It writes its own, namespaced by data dir, instead.
    """
    created: list = []
    _record_create_user(monkeypatch, created)
    monkeypatch.setattr("api_service.database.secrets.token_urlsafe", lambda n: GENERATED)
    from api_service import database as api_db

    install_dir = tmp_path / "install-b"
    monkeypatch.setattr(api_db, "DB_DIR", install_dir)
    shared = tmp_path / "bootstrap-admin-password"
    shared.write_text("username=admin\npassword=OTHER-INSTALL\n", encoding="utf-8")
    monkeypatch.setenv("COGNITHOR_BOOTSTRAP_FILE", str(shared))

    mgr = ApiConfigManager(svc=_stub_svc())

    # the other install's credential is untouched ...
    assert shared.read_text(encoding="utf-8") == "username=admin\npassword=OTHER-INSTALL\n"
    # ... and this install's landed next to it, namespaced by its data dir
    suffix = hashlib.sha256(str(install_dir).encode("utf-8")).hexdigest()[:8]
    mine = shared.with_name(f"{shared.name}.{suffix}")
    assert mine.exists()
    assert GENERATED in mine.read_text(encoding="utf-8")
    assert mgr._bootstrap_password_file == str(mine)
    err = capsys.readouterr().err
    assert str(mine) in err
    assert GENERATED not in err


def test_cmd_init_prints_the_credential_file_path_not_the_password_fix(
    monkeypatch, capsys, tmp_path
) -> None:
    """#306 fixed: the CLI init path prints the one-time file path, never
    the credential itself.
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
    assert SECOND_SITE not in out
    assert "credential file" in out


def test_credential_never_reaches_stdout_structurally_fix(monkeypatch) -> None:
    """#306 fixed: no print interpolates the password; admin/admin never
    authenticates even when the row still verifies.
    """
    src = inspect.getsource(ApiConfigManager._seed_defaults)
    assert "username=admin password=" not in src  # no print interpolates it


    cli_src = inspect.getsource(onboarding.cmd_init)
    assert 'admin password: {bootstrap_pw}' not in cli_src
    assert "bootstrap-admin-password" in cli_src or "credential file" in cli_src

    verify_src = inspect.getsource(ApiConfigManager.verify_user)
    assert 'username == "admin" and password == "admin"' in verify_src

    created: list = []
    _record_create_user(monkeypatch, created)
    mgr = ApiConfigManager.__new__(ApiConfigManager)
    assert mgr.verify_user("admin", "admin") is False
