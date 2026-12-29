"""The read-only ``doctor`` command (``cognithor --doctor``).

Q24/Q27: the console entry point had no way to check a deployment - the
onboarding module only had ``status`` (DB tables).  The doctor reports
python / data dir / databases / SQLCipher driver / admin credential / apps /
api config / providers / agents / server health, never prints a secret and
exits non-zero only on a real failure.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from cli_service import doctor


def _run_doctor(tmp_path: Path, *extra: str) -> subprocess.CompletedProcess:
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(home),
        "COGNITHOR_DATA_DIR": str(data),
        "COGNITHOR_BOOTSTRAP_FILE": str(tmp_path / "cred" / "bootstrap-admin-password"),
    }
    return subprocess.run(
        [sys.executable, "-m", "cli_service.server", "--doctor", *extra],
        cwd=Path(doctor.PROJECT_ROOT), env=env, capture_output=True, text=True,
        timeout=180,
    )


def test_version_flag_prints_the_package_version() -> None:
    r = subprocess.run(
        [sys.executable, "-m", "cli_service.server", "--version"],
        cwd=Path(doctor.PROJECT_ROOT), capture_output=True, text=True, timeout=120,
    )
    assert r.returncode == 0
    assert r.stdout.strip() == doctor.package_version()
    assert r.stdout.strip()


def test_is_encrypted_file_distinguishes_sqlcipher_from_sqlite(tmp_path: Path) -> None:
    plain = tmp_path / "plain.db"
    plain.write_bytes(b"SQLite format 3\x00" + b"\x00" * 32)
    cipher = tmp_path / "enc.db"
    cipher.write_bytes(b"\x11\x22\x33" + b"\x00" * 32)
    assert doctor._is_encrypted_file(plain) is False
    assert doctor._is_encrypted_file(cipher) is True


def test_doctor_without_a_database_fails_with_the_init_hint(tmp_path: Path) -> None:
    r = _run_doctor(tmp_path)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "[FAIL] databases" in r.stdout
    assert "--init" in r.stdout
    assert "DB-backed checks skipped" in r.stdout
    assert "Summary:" in r.stdout


def test_doctor_reports_a_failure_for_a_missing_data_dir(tmp_path: Path) -> None:
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(tmp_path / "home"),
        "COGNITHOR_DATA_DIR": str(tmp_path / "does-not-exist"),
    }
    r = subprocess.run(
        [sys.executable, "-m", "cli_service.server", "--doctor"],
        cwd=Path(doctor.PROJECT_ROOT), env=env, capture_output=True, text=True,
        timeout=180,
    )
    assert r.returncode == 1
    assert "[FAIL] data dir" in r.stdout
    assert "--init" in r.stdout


def test_doctor_never_prints_a_secret(tmp_path: Path, monkeypatch) -> None:
    """Provider keys are reported set/MISSING only - never their value."""
    secret = "sk-this-must-never-be-printed"

    class FakeProvider:
        name = "fake"
        models = ["m1"]
        api_key = secret

    class FakeTracker:
        def list_providers(self):
            return [FakeProvider()]

    captured: list[str] = []
    monkeypatch.setattr(doctor, "_add", lambda *a: captured.append(" ".join(map(str, a))))
    doctor.check_providers(FakeTracker())
    assert secret not in " ".join(captured)
    assert "key set" in " ".join(captured)


def test_admin_credential_shape_is_named_but_never_its_value(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """Q27: the file is username= + password= lines - the doctor says so
    without ever echoing the password (a whole-file paste gets a 401)."""
    secret = "SENTINEL-credential-value-never-printed"
    cred = tmp_path / "bootstrap-admin-password"
    cred.write_text(f"username=admin\npassword={secret}\n", encoding="utf-8")
    cred.chmod(0o600)
    monkeypatch.setattr(doctor, "BOOTSTRAP_FILE", cred)
    doctor.check_bootstrap_credential()
    out = capsys.readouterr().out
    assert "[OK] admin credential" in out
    assert "username= + password= lines" in out
    assert secret not in out


def test_admin_credential_bare_password_file_warns_with_shape_hint(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    cred = tmp_path / "bootstrap-admin-password"
    cred.write_text("just-one-bare-line\n", encoding="utf-8")
    monkeypatch.setattr(doctor, "BOOTSTRAP_FILE", cred)
    doctor.check_bootstrap_credential()
    out = capsys.readouterr().out
    assert "[WARN] admin credential" in out
    assert "bare password line" in out
    assert "username=" in out and "password=" in out
    assert "just-one-bare-line" not in out


def test_admin_credential_username_plus_bare_password_line_warns(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """Q25/Q27: `username=` + a bare password line looks like '2 lines' but
    cannot be read with the documented `password=` extraction."""
    secret = "BARE-PASSWORD-NEVER-PRINTED"
    cred = tmp_path / "bootstrap-admin-password"
    cred.write_text(f"username=admin\n{secret}\n", encoding="utf-8")
    cred.chmod(0o600)
    monkeypatch.setattr(doctor, "BOOTSTRAP_FILE", cred)
    doctor.check_bootstrap_credential()
    out = capsys.readouterr().out
    assert "[WARN] admin credential" in out
    assert "username= + bare password line" in out
    assert "password=" in out
    assert secret not in out


def test_admin_credential_missing_username_or_password_line_warns(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """Q25/Q27: a single `username=` or `password=` line is incomplete."""
    secret = "PASSWORD-NEVER-PRINTED"
    cred = tmp_path / "bootstrap-admin-password"
    cred.chmod(0o600) if cred.exists() else None
    monkeypatch.setattr(doctor, "BOOTSTRAP_FILE", cred)

    cred.write_text("username=admin\n", encoding="utf-8")
    doctor.check_bootstrap_credential()
    out = capsys.readouterr().out
    assert "[WARN] admin credential" in out
    assert "username= only (missing password= line)" in out

    cred.write_text(f"password={secret}\n", encoding="utf-8")
    doctor.check_bootstrap_credential()
    out2 = capsys.readouterr().out
    assert "[WARN] admin credential" in out2
    assert "password= only (missing username= line)" in out2
    assert secret not in out2


def test_admin_credential_missing_file_warns_with_the_override_hint(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    monkeypatch.setattr(doctor, "BOOTSTRAP_FILE", tmp_path / "missing")
    doctor.check_bootstrap_credential()
    out = capsys.readouterr().out
    assert "[WARN] admin credential" in out
    assert "COGNITHOR_BOOTSTRAP_FILE" in out
    assert "cognithor --init" in out


def test_doctor_hints_match_tui_menu_labels(monkeypatch, capsys) -> None:
    class EmptyTracker:
        def list_providers(self):
            return []

    class EmptyAgents:
        def list_agents(self):
            return []

    class EmptyApps:
        def list_enabled_agent_apps(self, _agent_id):
            return []

    doctor.check_providers(EmptyTracker())
    doctor.check_agents(EmptyAgents(), EmptyApps())
    out = capsys.readouterr().out
    assert "Provider Management" in out
    assert "Get started (guided setup)" in out


def test_admin_credential_prefers_namespaced_per_install_file(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    import hashlib

    data_dir = tmp_path / "data"
    suffix = hashlib.sha256(str(data_dir).encode("utf-8")).hexdigest()[:8]
    shared = tmp_path / "bootstrap-admin-password"
    shared.write_text("username=admin\npassword=OTHER-INSTALL-SECRET\n", encoding="utf-8")
    per_install = shared.with_name(f"{shared.name}.{suffix}")
    per_install.write_text("username=admin\npassword=THIS-INSTALL-SECRET\n", encoding="utf-8")
    per_install.chmod(0o600)
    monkeypatch.setattr(doctor, "DATA_DIR", data_dir)
    monkeypatch.setattr(doctor, "BOOTSTRAP_FILE", shared)
    doctor.check_bootstrap_credential()
    out = capsys.readouterr().out
    assert "[OK] admin credential" in out
    assert str(per_install) in out
    assert "per-install" in out
    assert "OTHER-INSTALL-SECRET" not in out
    assert "THIS-INSTALL-SECRET" not in out


def test_doctor_warns_on_small_max_past_actions(monkeypatch, capsys) -> None:
    class FakeAgent:
        def __init__(self, name: str, agent_id: str, max_past_actions: int):
            self.name = name
            self.agent_id = agent_id
            self.context_window = 1_000_000
            self.max_past_actions = max_past_actions
            self.model_ref = "opencode-go::beam-contributor"

    class FakeAgents:
        def list_agents(self):
            return [
                FakeAgent("small", "a1", 15),
                FakeAgent("good", "a2", 128),
            ]

    class FakeApps:
        def list_enabled_agent_apps(self, _agent_id):
            return ["read_from_file"]

    doctor.check_agents(FakeAgents(), FakeApps())
    out = capsys.readouterr().out
    assert "[WARN] agent: small (a1):" in out
    assert "small max_past_actions 15" in out
    assert "128 past actions" in out
    assert "[OK] agent: good (a2):" in out


def test_doctor_warns_on_stale_or_unregistered_model_ref(monkeypatch, capsys) -> None:
    class FakeProvider:
        name = "opencode-go"
        models = ["beam-contributor"]
        api_key = "sk-never-printed"

    class FakeTracker:
        def list_providers(self):
            return [FakeProvider()]

    class FakeAgent:
        def __init__(self, name: str, agent_id: str, model_ref: str):
            self.name = name
            self.agent_id = agent_id
            self.context_window = 1_000_000
            self.max_past_actions = 128
            self.model_ref = model_ref

    class FakeAgents:
        def list_agents(self):
            return [
                FakeAgent("bad-fmt", "a1", "just-a-model"),
                FakeAgent("bad-prov", "a2", "missing::m1"),
                FakeAgent("bad-model", "a3", "opencode-go::retired-model"),
                FakeAgent("ok", "a4", "opencode-go::beam-contributor"),
            ]

    class FakeApps:
        def list_enabled_agent_apps(self, _agent_id):
            return ["read_from_file"]

    doctor.check_agents(FakeAgents(), FakeApps(), tracker=FakeTracker())
    out = capsys.readouterr().out
    assert "[WARN] agent: bad-fmt (a1):" in out
    assert "malformed model_ref" in out
    assert "[WARN] agent: bad-prov (a2):" in out
    assert "provider 'missing' not found" in out
    assert "[WARN] agent: bad-model (a3):" in out
    assert "model 'retired-model' not registered on 'opencode-go'" in out
    assert "[OK] agent: ok (a4):" in out
    assert "sk-never-printed" not in out


def test_doctor_warns_on_opencode_missing_session_header(monkeypatch, capsys) -> None:
    """Q21/Q25/Q27: opencode.ai endpoints fail with HTTP 400 without x-opencode-session."""
    class FakeProvider:
        def __init__(self, name: str, headers_template: dict):
            self.name = name
            self.models = ["beam-contributor"]
            self.api_key = "sk-never-printed"
            self.base_url = "https://opencode.ai/zen/go/v1"
            self.headers_template = headers_template

    class FakeTracker:
        def list_providers(self):
            return [
                FakeProvider("oc-missing", {}),
                FakeProvider("oc-empty", {"x-opencode-session": "   "}),
                FakeProvider("oc-placeholder", {"x-opencode-session": "<uuid>"}),
                FakeProvider("oc-ok", {"X-OpenCode-Session": "00000000-0000-4000-8000-000000000000"}),
            ]

    doctor.check_providers(FakeTracker())
    out = capsys.readouterr().out
    assert "[WARN] provider: oc-missing:" in out
    assert "[WARN] provider: oc-empty:" in out
    assert "[WARN] provider: oc-placeholder:" in out
    assert "x-opencode-session" in out
    assert "[OK] provider: oc-ok:" in out
    assert "sk-never-printed" not in out


def test_admin_credential_warns_on_loose_permissions(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """Q25/Q27: bootstrap-admin-password should not be group/world-readable."""
    secret = "SENTINEL-loose-mode-never-printed"
    cred = tmp_path / "bootstrap-admin-password"
    cred.write_text(f"username=admin\npassword={secret}\n", encoding="utf-8")
    cred.chmod(0o600)
    cred.chmod(0o644)
    monkeypatch.setattr(doctor, "BOOTSTRAP_FILE", cred)
    doctor.check_bootstrap_credential()
    out = capsys.readouterr().out
    assert "[WARN] admin credential" in out
    assert "readable by group/others" in out
    assert "chmod 600" in out
    assert secret not in out


def test_doctor_warns_on_missing_or_malformed_provider_base_url(monkeypatch, capsys) -> None:
    """Q25/Q27: base_url must start with http:// or https://."""
    class FakeProvider:
        def __init__(self, name: str, base_url: str):
            self.name = name
            self.models = ["m1"]
            self.api_key = "sk-never-printed"
            self.base_url = base_url
            self.headers_template = {}

    class FakeTracker:
        def list_providers(self):
            return [
                FakeProvider("empty-url", ""),
                FakeProvider("no-scheme", "api.example.com/v1"),
                FakeProvider("good-url", "https://api.example.com/v1"),
            ]

    doctor.check_providers(FakeTracker())
    out = capsys.readouterr().out
    assert "[WARN] provider: empty-url:" in out
    assert "invalid base_url" in out
    assert "[WARN] provider: no-scheme:" in out
    assert "api.example.com/v1" in out
    assert "[OK] provider: good-url:" in out
    assert "sk-never-printed" not in out


def test_doctor_warns_on_invalid_api_port(capsys) -> None:
    """Q25/Q27: api_port must be an integer in 1..65535."""
    class FakeConfig:
        def __init__(self, port: str):
            self._port = port

        def get_all_config(self):
            return {"api_host": "127.0.0.1", "api_port": self._port}

    doctor.check_api_config(FakeConfig("abc"))
    doctor.check_api_config(FakeConfig("70000"))
    doctor.check_api_config(FakeConfig("0"))
    doctor.check_api_config(FakeConfig("4464"))
    out = capsys.readouterr().out
    assert out.count("invalid api_port") == 3
    assert "[OK] api config: 127.0.0.1:4464" in out


def test_admin_credential_warns_on_empty_or_unreadable_file(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """Q25/Q27: empty or unreadable bootstrap-admin-password must warn, not OK."""
    empty = tmp_path / "bootstrap-admin-password"
    empty.write_text("   \n\n", encoding="utf-8")
    empty.chmod(0o600)
    monkeypatch.setattr(doctor, "BOOTSTRAP_FILE", empty)
    doctor.check_bootstrap_credential()
    out = capsys.readouterr().out
    assert "[WARN] admin credential" in out
    assert "0 lines" in out
    assert "cognithor --init" in out

    monkeypatch.setattr(doctor, "_credential_shape", lambda _p: "unreadable")
    doctor.check_bootstrap_credential()
    out2 = capsys.readouterr().out
    assert "[WARN] admin credential" in out2
    assert "unreadable" in out2


def test_doctor_fails_on_empty_or_unreadable_database(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """Q24/Q27: empty (0 B) or unreadable DB files must fail loudly instead of
    being mislabelled as encrypted or crashing doctor."""
    db1 = tmp_path / "cognithor.db"
    db2 = tmp_path / "cognithor_logs.db"
    db1.write_bytes(b"")
    db2.write_bytes(b"SQLite format 3\x00" + b"\x00" * 32)
    monkeypatch.setattr(doctor, "DB_FILES", [db1, db2])
    assert doctor.check_databases() is False
    out = capsys.readouterr().out
    assert "[FAIL] databases" in out
    assert "cognithor.db is empty (0 B)" in out
    assert "cognithor_logs.db 48 B plain-text" in out

    db1.write_bytes(b"short")
    assert doctor.check_databases() is False
    out_trunc = capsys.readouterr().out
    assert "[FAIL] databases" in out_trunc
    assert "cognithor.db is truncated (5 B < 16 B header)" in out_trunc

    db1.write_bytes(b"SQLite format 3\x00" + b"\x00" * 32)
    def _boom(_p: Path) -> bool:
        raise PermissionError("denied")
    monkeypatch.setattr(doctor, "_is_encrypted_file", _boom)
    assert doctor.check_databases() is False
    out2 = capsys.readouterr().out
    assert "[FAIL] databases" in out2
    assert "unreadable (PermissionError)" in out2


def test_doctor_skips_db_backed_checks_when_db_header_is_truncated(tmp_path: Path) -> None:
    """Q24/Q27: avoid misleading cascading db-mode/open failures on a truncated DB."""
    data = tmp_path / "data"
    data.mkdir(exist_ok=True)
    (data / "cognithor.db").write_bytes(b"short")
    (data / "cognithor_logs.db").write_bytes(b"SQLite format 3\x00" + b"\x00" * 32)
    r = _run_doctor(tmp_path)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "[FAIL] databases" in r.stdout
    assert "truncated (5 B < 16 B header)" in r.stdout
    assert "DB-backed checks skipped - database failed validation" in r.stdout
    assert "no database yet" not in r.stdout
    assert "[OK] db mode" not in r.stdout


def test_doctor_warns_on_whitespace_or_placeholder_provider_api_key(capsys) -> None:
    """Q25/Q27: whitespace-only or <placeholder> api_key must warn without leaking value."""
    class FakeProvider:
        def __init__(self, name: str, api_key: str):
            self.name = name
            self.models = ["m1"]
            self.api_key = api_key
            self.base_url = "https://api.example.com/v1"
            self.headers_template = {}

    class FakeTracker:
        def list_providers(self):
            return [
                FakeProvider("ws-key", "   "),
                FakeProvider("ph-key", "<YOUR_API_KEY>"),
                FakeProvider("real-key", "sk-never-printed"),
            ]

    doctor.check_providers(FakeTracker())
    out = capsys.readouterr().out
    assert "[WARN] provider: ws-key: models 1, key MISSING" in out
    assert "[WARN] provider: ph-key: models 1, key PLACEHOLDER" in out
    assert "[OK] provider: real-key: models 1, key set" in out
    assert "<YOUR_API_KEY>" not in out
    assert "sk-never-printed" not in out


def test_doctor_fails_when_data_dir_is_a_file(tmp_path: Path) -> None:
    """Q24/Q27: COGNITHOR_DATA_DIR pointing at a regular file must fail, not OK."""
    not_a_dir = tmp_path / "data-file"
    not_a_dir.write_text("not a directory", encoding="utf-8")
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(tmp_path / "home"),
        "COGNITHOR_DATA_DIR": str(not_a_dir),
        "COGNITHOR_BOOTSTRAP_FILE": str(tmp_path / "cred" / "bootstrap-admin-password"),
    }
    r = subprocess.run(
        [sys.executable, "-m", "cli_service.server", "--doctor"],
        cwd=Path(doctor.PROJECT_ROOT), env=env, capture_output=True, text=True,
        timeout=180,
    )
    assert r.returncode == 1, r.stdout + r.stderr
    assert "[FAIL] data dir" in r.stdout
    assert "is not a directory" in r.stdout
    assert "COGNITHOR_DATA_DIR" in r.stdout


def test_doctor_fails_when_data_dir_lacks_rwx_access(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """Q24/Q27: DATA_DIR needs read, write, and execute (search) permission."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(doctor, "DATA_DIR", data_dir)
    monkeypatch.setattr(doctor.os, "access", lambda _p, mode: bool(mode & doctor.os.W_OK) and mode == doctor.os.W_OK)
    doctor.check_data_dir()
    out = capsys.readouterr().out
    assert "[FAIL] data dir" in out
    assert "not readable/writable/accessible" in out
    assert "chmod u+rwx" in out


def test_doctor_strips_and_defaults_whitespace_api_host(capsys) -> None:
    """Q25/Q27: whitespace-only api_host falls back to 0.0.0.0 and padded hosts are stripped."""
    class FakeConfig:
        def __init__(self, host: str):
            self._host = host

        def get_all_config(self):
            return {"api_host": self._host, "api_port": "4464"}

    assert doctor.check_api_config(FakeConfig("   ")) == ("0.0.0.0", "4464")
    assert doctor.check_api_config(FakeConfig(" 127.0.0.1 ")) == ("127.0.0.1", "4464")
    out = capsys.readouterr().out
    assert "[OK] api config: 0.0.0.0:4464" in out
    assert "[OK] api config: 127.0.0.1:4464" in out


def test_doctor_warns_on_falsy_zero_api_port(capsys) -> None:
    """Q25/Q27: integer api_port=0 must warn as invalid instead of defaulting to 4464."""
    class FakeConfig:
        def __init__(self, port):
            self._port = port

        def get_all_config(self):
            return {"api_host": "127.0.0.1", "api_port": self._port}

    assert doctor.check_api_config(FakeConfig(0)) == ("127.0.0.1", "0")
    assert doctor.check_api_config(FakeConfig(None)) == ("127.0.0.1", "4464")
    assert doctor.check_api_config(FakeConfig("   ")) == ("127.0.0.1", "4464")
    out = capsys.readouterr().out
    assert "[WARN] api config: 127.0.0.1:0 - invalid api_port" in out
    assert out.count("[OK] api config: 127.0.0.1:4464") == 2


def test_doctor_warns_when_apps_dir_is_not_a_directory_or_unreadable(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """Q25/Q27: non-directory or unreadable APPS_DIR must warn, not crash doctor."""
    apps_file = tmp_path / "apps"
    apps_file.write_text("not a dir", encoding="utf-8")
    monkeypatch.setattr(doctor, "APPS_DIR", apps_file)
    doctor.check_apps()
    out = capsys.readouterr().out
    assert "[WARN] apps: apps path is not a directory:" in out

    apps_dir = tmp_path / "apps_unreadable"
    apps_dir.mkdir()
    monkeypatch.setattr(doctor, "APPS_DIR", apps_dir)

    def _boom(_self: Path):
        raise PermissionError("denied")

    monkeypatch.setattr(Path, "iterdir", _boom)
    doctor.check_apps()
    out2 = capsys.readouterr().out
    assert "[WARN] apps: apps directory unreadable (PermissionError):" in out2


def test_doctor_warns_when_bootstrap_credential_is_not_a_file(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """Q25/Q27: directory at BOOTSTRAP_FILE must warn as not a regular file."""
    cred_dir = tmp_path / "bootstrap-admin-password"
    cred_dir.mkdir()
    monkeypatch.setattr(doctor, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(doctor, "BOOTSTRAP_FILE", cred_dir)
    doctor.check_bootstrap_credential()
    out = capsys.readouterr().out
    assert "[WARN] admin credential:" in out
    assert "is not a regular file" in out
    assert "COGNITHOR_BOOTSTRAP_FILE" in out


def test_doctor_check_server_brackets_ipv6_host(monkeypatch, capsys) -> None:
    """Q24/Q27: bare IPv6 hosts like ::1 must be bracketed in the /health URL."""
    seen: list[str] = []

    class FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self) -> bytes:
            return b'{"status": "healthy", "version": "0.1.0"}'

    def _fake_urlopen(url: str, timeout: int = 2):
        seen.append(url)
        return FakeResp()

    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen)
    doctor.check_server("::1", "4464")
    doctor.check_server("[::1]", "4464")
    doctor.check_server("::", "4464")
    out = capsys.readouterr().out
    assert seen == [
        "http://[::1]:4464/health",
        "http://[::1]:4464/health",
        "http://127.0.0.1:4464/health",
    ]
    assert out.count("[OK] server:") == 3


def test_doctor_check_server_skips_invalid_port(monkeypatch, capsys) -> None:
    """Q24/Q27: invalid api_port skips urlopen instead of emitting a URL error."""
    called = False

    def _fail_urlopen(url: str, timeout: int = 2):
        nonlocal called
        called = True
        raise AssertionError(f"urlopen should not be called for invalid port: {url}")

    monkeypatch.setattr("urllib.request.urlopen", _fail_urlopen)
    for bad_port in ("0", "65536", "abc", ""):
        doctor.check_server("127.0.0.1", bad_port)
    out = capsys.readouterr().out
    assert not called
    assert out.count("skipped health check - invalid api_port") == 4


def test_doctor_warns_when_db_path_is_not_a_regular_file(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """Q24/Q27: a directory at a DB path fails validation as not a regular file."""
    db_dir = tmp_path / "cognithor.db"
    db_dir.mkdir()
    log_db = tmp_path / "cognithor_logs.db"
    log_db.write_bytes(b"SQLite format 3\x00" + b"\x00" * 32)
    monkeypatch.setattr(doctor, "DB_FILES", [db_dir, log_db])
    assert doctor.check_databases() is False
    out = capsys.readouterr().out
    assert "[FAIL] databases:" in out
    assert "cognithor.db is not a regular file" in out
    assert "cognithor_logs.db" in out


def test_doctor_check_server_warns_on_unexpected_health_payload(monkeypatch, capsys) -> None:
    """Q24/Q27: non-dict or status-less /health JSON warns instead of reporting [OK] -> None."""
    payloads = [b"[]", b'{"ok": true}', b'{"status": "healthy", "version": "0.1.0"}']

    def _make_urlopen():
        idx = 0

        class FakeResp:
            def __init__(self, data: bytes):
                self._data = data

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self) -> bytes:
                return self._data

        def _fake(_url: str, timeout: int = 2):
            nonlocal idx
            data = payloads[idx]
            idx += 1
            return FakeResp(data)

        return _fake

    monkeypatch.setattr("urllib.request.urlopen", _make_urlopen())
    doctor.check_server("127.0.0.1", "4464")
    doctor.check_server("127.0.0.1", "4464")
    doctor.check_server("127.0.0.1", "4464")
    out = capsys.readouterr().out
    assert out.count("returned unexpected health payload") == 2
    assert out.count("[WARN] server:") == 2
    assert "[OK] server: http://127.0.0.1:4464/health -> healthy (v0.1.0)" in out


def test_doctor_check_server_warns_on_non_healthy_status(monkeypatch, capsys) -> None:
    """Q24/Q27: empty, null, or degraded /health status warns instead of reporting [OK]."""
    payloads = [
        b'{"status": null, "version": "0.1.0"}',
        b'{"status": "  ", "version": "0.1.0"}',
        b'{"status": "degraded", "version": "0.1.0"}',
        b'{"status": "healthy", "version": "0.1.0"}',
    ]

    def _make_urlopen():
        idx = 0

        class FakeResp:
            def __init__(self, data: bytes):
                self._data = data

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self) -> bytes:
                return self._data

        def _fake(_url: str, timeout: int = 2):
            nonlocal idx
            data = payloads[idx]
            idx += 1
            return FakeResp(data)

        return _fake

    monkeypatch.setattr("urllib.request.urlopen", _make_urlopen())
    for _ in payloads:
        doctor.check_server("127.0.0.1", "4464")
    out = capsys.readouterr().out
    assert out.count("reported non-healthy status") == 3
    assert out.count("[WARN] server:") == 3
    assert "[OK] server: http://127.0.0.1:4464/health -> healthy (v0.1.0)" in out


def test_doctor_check_server_omits_missing_or_blank_version(monkeypatch, capsys) -> None:
    """Q24/Q27: missing, null, or blank /health version omits '(vNone)' cleanly."""
    payloads = [
        b'{"status": "healthy"}',
        b'{"status": "healthy", "version": null}',
        b'{"status": "healthy", "version": "  "}',
        b'{"status": "healthy", "version": "0.1.0"}',
    ]

    def _make_urlopen():
        idx = 0

        class FakeResp:
            def __init__(self, data: bytes):
                self._data = data

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self) -> bytes:
                return self._data

        def _fake(_url: str, timeout: int = 2):
            nonlocal idx
            data = payloads[idx]
            idx += 1
            return FakeResp(data)

        return _fake

    monkeypatch.setattr("urllib.request.urlopen", _make_urlopen())
    for _ in payloads:
        doctor.check_server("127.0.0.1", "4464")
    out = capsys.readouterr().out
    assert "(vNone)" not in out
    assert "(v  )" not in out
    assert out.count("[OK] server: http://127.0.0.1:4464/health -> healthy\n") == 3
    assert "[OK] server: http://127.0.0.1:4464/health -> healthy (v0.1.0)" in out


def test_doctor_check_server_strips_status_and_version_whitespace(monkeypatch, capsys) -> None:
    """Q24/Q27: padded /health status and version values are stripped in [OK] output."""
    class FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self) -> bytes:
            return b'{"status": "  healthy  ", "version": "  0.1.0  "}'

    monkeypatch.setattr("urllib.request.urlopen", lambda _url, timeout=2: FakeResp())
    doctor.check_server("127.0.0.1", "4464")
    out = capsys.readouterr().out
    assert "[OK] server: http://127.0.0.1:4464/health -> healthy (v0.1.0)" in out


def test_doctor_check_server_warns_on_non_json_health_payload(monkeypatch, capsys) -> None:
    """Q24/Q27: non-JSON or invalid UTF-8 /health body warns about another service, not unreachable."""
    payloads = [b"<html>ok</html>", b"\xff\xfe", b'{"status": "healthy", "version": "0.1.0"}']

    def _make_urlopen():
        idx = 0

        class FakeResp:
            def __init__(self, data: bytes):
                self._data = data

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self) -> bytes:
                return self._data

        def _fake(_url: str, timeout: int = 2):
            nonlocal idx
            data = payloads[idx]
            idx += 1
            return FakeResp(data)

        return _fake

    monkeypatch.setattr("urllib.request.urlopen", _make_urlopen())
    for _ in payloads:
        doctor.check_server("127.0.0.1", "4464")
    out = capsys.readouterr().out
    assert out.count("returned non-JSON health payload") == 2
    assert out.count("verify another service is not bound to this port") == 2
    assert "not reachable" not in out
    assert "[OK] server: http://127.0.0.1:4464/health -> healthy (v0.1.0)" in out


def test_doctor_check_server_warns_on_http_error(monkeypatch, capsys) -> None:
    """Q24/Q27: HTTP 4xx/5xx from /health reports the status code, not unreachable."""
    from urllib.error import HTTPError

    def _fake(url: str, timeout: int = 2):
        raise HTTPError(url, 503, "Service Unavailable", hdrs=None, fp=None)

    monkeypatch.setattr("urllib.request.urlopen", _fake)
    doctor.check_server("127.0.0.1", "4464")
    out = capsys.readouterr().out
    assert "[WARN] server: http://127.0.0.1:4464/health returned HTTP 503" in out
    assert "check the server logs" in out
    assert "not reachable" not in out


def test_doctor_check_server_normalizes_empty_padded_and_wildcard_hosts(
    monkeypatch, capsys
) -> None:
    """Q24/Q27: empty, whitespace, padded, and bracketed wildcard hosts normalize cleanly."""
    seen: list[str] = []

    class FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self) -> bytes:
            return b'{"status": "healthy", "version": "0.1.0"}'

    def _fake_urlopen(url: str, timeout: int = 2):
        seen.append(url)
        return FakeResp()

    monkeypatch.setattr("urllib.request.urlopen", _fake_urlopen)
    for host in ("", "   ", "[::]", " 127.0.0.1 ", " ::1 "):
        doctor.check_server(host, "4464")
    out = capsys.readouterr().out
    assert seen == [
        "http://127.0.0.1:4464/health",
        "http://127.0.0.1:4464/health",
        "http://127.0.0.1:4464/health",
        "http://127.0.0.1:4464/health",
        "http://[::1]:4464/health",
    ]
    assert out.count("[OK] server:") == 5


def test_cmd_doctor_clears_results_between_calls(tmp_path: Path, monkeypatch, capsys) -> None:
    """Q24/Q27: repeated in-process cmd_doctor() calls do not accumulate stale results."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(doctor, "DATA_DIR", data_dir)
    monkeypatch.setattr(doctor, "DB_PATH", data_dir / "cognithor.db")
    monkeypatch.setattr(doctor, "LOG_DB_PATH", data_dir / "cognithor_logs.db")
    monkeypatch.setattr(doctor, "DB_FILES", [doctor.DB_PATH, doctor.LOG_DB_PATH])
    monkeypatch.setattr(doctor, "BOOTSTRAP_FILE", tmp_path / "missing-cred")
    monkeypatch.setattr(doctor, "APPS_DIR", tmp_path / "missing-apps")

    # Seed a stale failure before the first call.
    doctor._results.append((doctor.FAIL, "stale", "leftover from previous run", ""))
    rc1 = doctor.cmd_doctor()
    out1 = capsys.readouterr().out
    # First call fails only because databases are missing (not the stale entry).
    assert rc1 == 1
    first_count = len(doctor._results)
    assert first_count == 6
    assert "stale" not in [r[1] for r in doctor._results]

    rc2 = doctor.cmd_doctor()
    out2 = capsys.readouterr().out
    assert rc2 == 1
    assert len(doctor._results) == first_count
    assert out1.splitlines()[-2] == out2.splitlines()[-2]


def test_doctor_warns_on_empty_side_model_ref_even_without_tracker(capsys) -> None:
    """Q25/Q27: '::model', 'provider::', or '  ::  ' report malformed model_ref
    instead of 'provider not found', even when tracker is unavailable."""
    class FakeAgent:
        def __init__(self, name: str, agent_id: str, model_ref: str):
            self.name = name
            self.agent_id = agent_id
            self.model_ref = model_ref
            self.context_window = 1_000_000
            self.max_past_actions = 128

    class FakeAgents:
        def list_agents(self):
            return [
                FakeAgent("empty-prov", "a1", "::m1"),
                FakeAgent("empty-model", "a2", "opencode-go::"),
                FakeAgent("ws-both", "a3", "  ::  "),
                FakeAgent("no-sep", "a4", "bare-model"),
            ]

    class FakeApps:
        def list_enabled_agent_apps(self, _agent_id):
            return ["read_from_file"]

    doctor.check_agents(FakeAgents(), FakeApps(), tracker=None)
    out = capsys.readouterr().out
    assert out.count("malformed model_ref") == 4
    assert "provider '' not found" not in out
    assert "not registered" not in out


def test_doctor_treats_whitespace_model_ref_as_no_model_linked(capsys) -> None:
    """Q25/Q27: whitespace-only model_ref should report 'no model linked' and '-'."""
    class FakeAgent:
        def __init__(self, name: str, agent_id: str, model_ref):
            self.name = name
            self.agent_id = agent_id
            self.model_ref = model_ref
            self.context_window = 1_000_000
            self.max_past_actions = 128

    class FakeAgents:
        def list_agents(self):
            return [
                FakeAgent("ws-only", "a1", "   \t  "),
                FakeAgent("empty", "a2", ""),
                FakeAgent("none", "a3", None),
            ]

    class FakeApps:
        def list_enabled_agent_apps(self, _agent_id):
            return ["read_from_file"]

    doctor.check_agents(FakeAgents(), FakeApps(), tracker=None)
    out = capsys.readouterr().out
    assert out.count("no model linked") == 3
    assert out.count("model -") == 3
    assert "malformed model_ref" not in out


def test_doctor_warns_on_whitespace_around_model_ref_separator(capsys) -> None:
    """Q25/Q27: whitespace around '::' reports malformed model_ref even without tracker."""
    class FakeAgent:
        def __init__(self, name: str, agent_id: str, model_ref: str):
            self.name = name
            self.agent_id = agent_id
            self.model_ref = model_ref
            self.context_window = 1_000_000
            self.max_past_actions = 128

    class FakeAgents:
        def list_agents(self):
            return [
                FakeAgent("ws-prov", "a1", "opencode-go ::m1"),
                FakeAgent("ws-model", "a2", "opencode-go:: m1"),
                FakeAgent("ws-both", "a3", "opencode-go :: m1"),
                FakeAgent("clean", "a4", "opencode-go::m1"),
            ]

    class FakeApps:
        def list_enabled_agent_apps(self, _agent_id):
            return ["read_from_file"]

    doctor.check_agents(FakeAgents(), FakeApps(), tracker=None)
    out = capsys.readouterr().out
    assert out.count("malformed model_ref") == 3
    assert "[OK] agent: clean (a4):" in out


def test_doctor_warns_on_outer_whitespace_in_model_ref(capsys) -> None:
    """Q25/Q27: leading/trailing whitespace in model_ref reports malformed model_ref."""
    class FakeAgent:
        def __init__(self, name: str, agent_id: str, model_ref: str):
            self.name = name
            self.agent_id = agent_id
            self.model_ref = model_ref
            self.context_window = 1_000_000
            self.max_past_actions = 128

    class FakeAgents:
        def list_agents(self):
            return [
                FakeAgent("lead-ws", "a1", " opencode-go::m1"),
                FakeAgent("trail-ws", "a2", "opencode-go::m1 "),
                FakeAgent("both-ws", "a3", "  opencode-go::m1  "),
                FakeAgent("clean", "a4", "opencode-go::m1"),
            ]

    class FakeApps:
        def list_enabled_agent_apps(self, _agent_id):
            return ["read_from_file"]

    doctor.check_agents(FakeAgents(), FakeApps(), tracker=None)
    out = capsys.readouterr().out
    assert out.count("malformed model_ref") == 3
    assert "[OK] agent: clean (a4):" in out


def test_doctor_warns_on_blank_only_provider_models(capsys) -> None:
    """Q25/Q27: blank/whitespace-only entries in provider.models should not count as registered."""
    class FakeProvider:
        def __init__(self, name: str, models, api_key: str = "real-key"):
            self.name = name
            self.models = models
            self.api_key = api_key
            self.base_url = "https://example.invalid/v1"
            self.headers_template = {}

    class FakeTracker:
        def list_providers(self):
            return [
                FakeProvider("blank-models", ["", "   \t  "]),
                FakeProvider("mixed-models", ["", "m1", "  "]),
                FakeProvider("non-str-models", [None, 123]),
            ]

    doctor.check_providers(FakeTracker())
    out = capsys.readouterr().out
    assert "[WARN] provider: blank-models: models 0, key set" in out
    assert "[OK] provider: mixed-models: models 1, key set" in out
    assert "[WARN] provider: non-str-models: models 0, key set" in out


def test_doctor_ignores_non_sequence_provider_models(capsys) -> None:
    """Q25/Q27: bare string or non-sequence provider.models should report models 0; dict is canonical."""
    class FakeProvider:
        def __init__(self, name: str, models, api_key: str = "real-key"):
            self.name = name
            self.models = models
            self.api_key = api_key
            self.base_url = "https://example.invalid/v1"
            self.headers_template = {}

    class FakeTracker:
        def list_providers(self):
            return [
                FakeProvider("str-models", "model-a"),
                FakeProvider("int-models", 42),
                FakeProvider("bad-dict-models", {None: "x", 7: "y", "": "z"}),
                FakeProvider("dict-models", {"model-a": True}),
                FakeProvider("list-models", ["model-a"]),
            ]

    doctor.check_providers(FakeTracker())
    out = capsys.readouterr().out
    assert "[WARN] provider: str-models: models 0, key set" in out
    assert "[WARN] provider: int-models: models 0, key set" in out
    assert "[WARN] provider: bad-dict-models: models 0, key set" in out
    assert "[OK] provider: dict-models: models 1, key set" in out
    assert "[OK] provider: list-models: models 1, key set" in out


def test_doctor_accepts_canonical_dict_models_in_providers_and_agents(capsys) -> None:
    """Q25/Q27: console-stored ProviderRecord.models is a dict; doctor must not warn."""
    class FakeProvider:
        def __init__(self, name: str, models):
            self.name = name
            self.models = models
            self.api_key = "real-key"
            self.base_url = "https://opencode.ai/zen/go/v1"
            self.headers_template = {"x-opencode-session": "8f14e45f-ceea-467a-9a3c-1d0e8f9a6c2b"}

    class FakeTracker:
        def list_providers(self):
            return [FakeProvider("opencode-go", {"hy4-flash": "hy4-flash"})]

    class FakeAgent:
        agent_id = "a1"
        name = "console-agent"
        model_ref = "opencode-go::hy4-flash"
        context_window = 1_000_000
        max_past_actions = 128

    class FakeAgents:
        def list_agents(self):
            return [FakeAgent()]

    class FakeApps:
        def list_enabled_agent_apps(self, _agent_id):
            return ["read_from_file"]

    tracker = FakeTracker()
    doctor.check_providers(tracker)
    doctor.check_agents(FakeAgents(), FakeApps(), tracker=tracker)
    out = capsys.readouterr().out
    assert "[OK] provider: opencode-go: models 1, key set" in out
    assert "[OK] agent: console-agent (a1):" in out
    assert "not registered" not in out


def test_doctor_check_agents_ignores_non_sequence_provider_models(capsys) -> None:
    """Q25/Q27: check_agents should not crash or substring-match non-sequence provider.models."""
    class FakeProvider:
        def __init__(self, name: str, models):
            self.name = name
            self.models = models

    class FakeTracker:
        def list_providers(self):
            return [
                FakeProvider("str-prov", "model-alpha"),
                FakeProvider("int-prov", 42),
                FakeProvider("dict-prov", {"m1": True}),
                FakeProvider("list-prov", ["m1"]),
            ]

    class FakeAgent:
        def __init__(self, name: str, agent_id: str, model_ref: str):
            self.name = name
            self.agent_id = agent_id
            self.model_ref = model_ref
            self.context_window = 1_000_000
            self.max_past_actions = 128

    class FakeAgents:
        def list_agents(self):
            return [
                FakeAgent("a-str", "a1", "str-prov::alpha"),
                FakeAgent("a-int", "a2", "int-prov::m1"),
                FakeAgent("a-dict", "a3", "dict-prov::m1"),
                FakeAgent("a-ok", "a4", "list-prov::m1"),
            ]

    class FakeApps:
        def list_enabled_agent_apps(self, _agent_id):
            return ["read_from_file"]

    doctor.check_agents(FakeAgents(), FakeApps(), tracker=FakeTracker())
    out = capsys.readouterr().out
    assert "model 'alpha' not registered on 'str-prov'" in out
    assert "model 'm1' not registered on 'int-prov'" in out
    assert "[OK] agent: a-dict (a3):" in out
    assert "[OK] agent: a-ok (a4):" in out


def test_doctor_check_agents_warns_on_non_int_limits(capsys) -> None:
    """Q25/Q27: check_agents reports non-int/bool/None context_window and max_past_actions."""
    class FakeAgent:
        def __init__(self, name: str, agent_id: str, ctx, past):
            self.name = name
            self.agent_id = agent_id
            self.model_ref = "p::m1"
            self.context_window = ctx
            self.max_past_actions = past

    class FakeAgents:
        def list_agents(self):
            return [
                FakeAgent("a-none", "a1", None, None),
                FakeAgent("a-str", "a2", "1000000", "128"),
                FakeAgent("a-bool", "a3", True, False),
                FakeAgent("a-ok", "a4", 1_000_000, 128),
            ]

    class FakeApps:
        def list_enabled_agent_apps(self, _agent_id):
            return ["read_from_file"]

    doctor.check_agents(FakeAgents(), FakeApps())
    out = capsys.readouterr().out
    assert "invalid context_window None" in out
    assert "invalid max_past_actions None" in out
    assert "invalid context_window '1000000'" in out
    assert "invalid max_past_actions '128'" in out
    assert "invalid context_window True" in out
    assert "invalid max_past_actions False" in out
    assert "[OK] agent: a-ok (a4): ctx 1000000, past 128, apps 1, model p::m1" in out


def test_doctor_check_agents_warns_on_non_string_model_ref(capsys) -> None:
    """Q25/Q27: non-string non-None model_ref reports malformed model_ref instead of no model linked."""
    class FakeAgent:
        def __init__(self, name: str, agent_id: str, model_ref):
            self.name = name
            self.agent_id = agent_id
            self.model_ref = model_ref
            self.context_window = 1_000_000
            self.max_past_actions = 128

    class FakeAgents:
        def list_agents(self):
            return [
                FakeAgent("a-int", "a1", 123),
                FakeAgent("a-bool", "a2", True),
                FakeAgent("a-list", "a3", ["p::m1"]),
                FakeAgent("a-none", "a4", None),
                FakeAgent("a-ok", "a5", "p::m1"),
            ]

    class FakeApps:
        def list_enabled_agent_apps(self, _agent_id):
            return ["read_from_file"]

    doctor.check_agents(FakeAgents(), FakeApps())
    out = capsys.readouterr().out
    assert "malformed model_ref 123 (expected provider::model)" in out
    assert "malformed model_ref True (expected provider::model)" in out
    assert "malformed model_ref ['p::m1'] (expected provider::model)" in out
    assert "a-none (a4): ctx 1000000, past 128, apps 1, model - - no model linked" in out
    assert "[OK] agent: a-ok (a5): ctx 1000000, past 128, apps 1, model p::m1" in out


def test_doctor_check_bootstrap_warns_on_empty_password(tmp_path, monkeypatch, capsys) -> None:
    """Q25/Q27: username= + blank password= warns instead of reporting OK (never prints values)."""
    cred = tmp_path / "bootstrap-admin-password"
    cred.write_text("username=user-secret-never-printed\npassword=\n", encoding="utf-8")
    cred.chmod(0o600)
    monkeypatch.setattr(doctor, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(doctor, "BOOTSTRAP_FILE", cred)

    doctor.check_bootstrap_credential()
    out = capsys.readouterr().out
    assert "[WARN] admin credential:" in out
    assert "empty password" in out
    assert "user-secret-never-printed" not in out

    # Non-empty password with surrounding whitespace around '=' still reports OK.
    cred.write_text("username = admin\npassword = secret-value-never-printed\n", encoding="utf-8")
    doctor.check_bootstrap_credential()
    out = capsys.readouterr().out
    assert "[OK] admin credential:" in out
    assert "username= + password= lines" in out
    assert "secret-value-never-printed" not in out


def test_doctor_check_bootstrap_warns_on_empty_username(tmp_path, monkeypatch, capsys) -> None:
    """Q25/Q27: empty username= (with or without password=) warns without printing values."""
    cred = tmp_path / "bootstrap-admin-password"
    cred.chmod(0o600) if cred.exists() else None
    cred.write_text("username=\npassword=secret-never-printed\n", encoding="utf-8")
    cred.chmod(0o600)
    monkeypatch.setattr(doctor, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(doctor, "BOOTSTRAP_FILE", cred)

    doctor.check_bootstrap_credential()
    out = capsys.readouterr().out
    assert "[WARN] admin credential:" in out
    assert "empty username= + password= lines" in out
    assert "secret-never-printed" not in out

    cred.write_text("username=   \npassword=   \n", encoding="utf-8")
    doctor.check_bootstrap_credential()
    out2 = capsys.readouterr().out
    assert "[WARN] admin credential:" in out2
    assert "empty username= + empty password= lines" in out2


def test_doctor_check_providers_warns_on_base_url_without_host(capsys) -> None:
    """Q25/Q27: scheme-only or hostless base_url warns instead of reporting OK."""
    class FakeProvider:
        def __init__(self, name: str, base_url: str | None):
            self.name = name
            self.base_url = base_url
            self.models = ["m1"]
            self.api_key = "sk-never-printed"
            self.headers_template = {}

    class FakeTracker:
        def list_providers(self):
            return [
                FakeProvider("p-scheme-http", "http://"),
                FakeProvider("p-scheme-https", "https://"),
                FakeProvider("p-no-host", "https:///v1/chat"),
                FakeProvider("p-ok", "https://example.invalid/v1"),
            ]

    doctor.check_providers(FakeTracker())
    out = capsys.readouterr().out
    assert "sk-never-printed" not in out
    assert "[WARN] provider: p-scheme-http: models 1, key set - invalid base_url 'http://'" in out
    assert "[WARN] provider: p-scheme-https: models 1, key set - invalid base_url 'https://'" in out
    assert "[WARN] provider: p-no-host: models 1, key set - invalid base_url 'https:///v1/chat'" in out
    assert "[OK] provider: p-ok: models 1, key set" in out


def test_doctor_check_providers_warns_on_malformed_base_url_netloc(capsys) -> None:
    """Q25/Q27: port-only, userinfo-only, whitespace-host, or bad-port base_url warns."""
    class FakeProvider:
        def __init__(self, name: str, base_url: str | None):
            self.name = name
            self.base_url = base_url
            self.models = ["m1"]
            self.api_key = "sk-never-printed"
            self.headers_template = {}

    class FakeTracker:
        def list_providers(self):
            return [
                FakeProvider("p-port-only", "https://:443/v1"),
                FakeProvider("p-userinfo-only", "https://user@/v1"),
                FakeProvider("p-ws-host", "https://bad host/v1"),
                FakeProvider("p-bad-port", "https://example.invalid:abc/v1"),
                FakeProvider("p-ok-port", "https://example.invalid:8443/v1"),
            ]

    doctor.check_providers(FakeTracker())
    out = capsys.readouterr().out
    assert "sk-never-printed" not in out
    assert "[WARN] provider: p-port-only: models 1, key set - invalid base_url 'https://:443/v1'" in out
    assert "[WARN] provider: p-userinfo-only: models 1, key set - invalid base_url (contains embedded userinfo;" in out
    assert "user@" not in out
    assert "[WARN] provider: p-ws-host: models 1, key set - invalid base_url 'https://bad host/v1'" in out
    assert "[WARN] provider: p-bad-port: models 1, key set - invalid base_url 'https://example.invalid:abc/v1'" in out
    assert "[OK] provider: p-ok-port: models 1, key set" in out


def test_doctor_check_providers_warns_on_zero_base_url_port(capsys) -> None:
    """Q25/Q27: base_url with port 0 warns instead of reporting OK."""
    class FakeProvider:
        def __init__(self, name: str, base_url: str | None):
            self.name = name
            self.base_url = base_url
            self.models = ["m1"]
            self.api_key = "sk-never-printed"
            self.headers_template = {}

    class FakeTracker:
        def list_providers(self):
            return [
                FakeProvider("p-zero-port", "https://example.invalid:0/v1"),
                FakeProvider("p-empty-port", "https://example.invalid:/v1"),
                FakeProvider("p-ok-port", "https://example.invalid:443/v1"),
            ]

    doctor.check_providers(FakeTracker())
    out = capsys.readouterr().out
    assert "sk-never-printed" not in out
    assert "[WARN] provider: p-zero-port: models 1, key set - invalid base_url 'https://example.invalid:0/v1'" in out
    assert "[OK] provider: p-empty-port: models 1, key set" in out
    assert "[OK] provider: p-ok-port: models 1, key set" in out


def test_doctor_check_api_config_warns_on_whitespace_host(capsys) -> None:
    """Q25/Q27: api_host containing whitespace warns instead of reporting OK."""
    class FakeConfigMgr:
        def __init__(self, cfg: dict):
            self._cfg = cfg

        def get_all_config(self) -> dict:
            return self._cfg

    doctor.check_api_config(FakeConfigMgr({"api_host": "127.0.0.1 4464", "api_port": "4464"}))
    doctor.check_api_config(FakeConfigMgr({"api_host": "127.0.0.1", "api_port": "4464"}))
    out = capsys.readouterr().out
    assert "[WARN] api config: '127.0.0.1 4464':4464 - invalid api_host (contains whitespace)" in out
    assert "[OK] api config: 127.0.0.1:4464" in out


def test_doctor_check_server_skips_whitespace_host(capsys) -> None:
    """Q25/Q27: check_server skips health check when api_host contains whitespace."""
    doctor.check_server("127.0.0.1 4464", "4464")
    out = capsys.readouterr().out
    assert "[WARN] server: skipped health check - invalid api_host '127.0.0.1 4464'" in out


def test_doctor_check_api_config_warns_on_scheme_or_path_host(capsys) -> None:
    """Q25/Q27: api_host containing a URL scheme or path warns instead of reporting OK."""
    class FakeConfigMgr:
        def __init__(self, cfg: dict):
            self._cfg = cfg

        def get_all_config(self) -> dict:
            return self._cfg

    doctor.check_api_config(FakeConfigMgr({"api_host": "http://127.0.0.1", "api_port": "4464"}))
    doctor.check_api_config(FakeConfigMgr({"api_host": "127.0.0.1/health", "api_port": "4464"}))
    doctor.check_api_config(FakeConfigMgr({"api_host": "0.0.0.0", "api_port": "4464"}))
    out = capsys.readouterr().out
    assert "[WARN] api config: 'http://127.0.0.1':4464 - invalid api_host (expected host or IP, not a URL/path)" in out
    assert "[WARN] api config: '127.0.0.1/health':4464 - invalid api_host (expected host or IP, not a URL/path)" in out
    assert "[OK] api config: 0.0.0.0:4464" in out


def test_doctor_check_server_skips_scheme_or_path_host(capsys) -> None:
    """Q25/Q27: check_server skips health check when api_host contains a URL scheme or path."""
    doctor.check_server("http://127.0.0.1", "4464")
    doctor.check_server("127.0.0.1/health", "4464")
    out = capsys.readouterr().out
    assert "[WARN] server: skipped health check - invalid api_host 'http://127.0.0.1' (expected host or IP, not a URL/path)" in out
    assert "[WARN] server: skipped health check - invalid api_host '127.0.0.1/health' (expected host or IP, not a URL/path)" in out


def test_doctor_check_api_config_warns_on_port_query_or_fragment_in_host(capsys) -> None:
    """Q25/Q27: api_host with embedded port, query, or fragment warns; IPv6 literals stay OK."""
    class FakeConfigMgr:
        def __init__(self, cfg: dict):
            self._cfg = cfg

        def get_all_config(self) -> dict:
            return self._cfg

    doctor.check_api_config(FakeConfigMgr({"api_host": "127.0.0.1:4464", "api_port": "4464"}))
    doctor.check_api_config(FakeConfigMgr({"api_host": "127.0.0.1?x=1", "api_port": "4464"}))
    doctor.check_api_config(FakeConfigMgr({"api_host": "127.0.0.1#frag", "api_port": "4464"}))
    doctor.check_api_config(FakeConfigMgr({"api_host": "::1", "api_port": "4464"}))
    doctor.check_api_config(FakeConfigMgr({"api_host": "[::1]", "api_port": "4464"}))
    out = capsys.readouterr().out
    assert "[WARN] api config: '127.0.0.1:4464':4464 - invalid api_host (expected host or IP without port; set the port in api_port)" in out
    assert "[WARN] api config: '127.0.0.1?x=1':4464 - invalid api_host (expected host or IP, not a URL query/fragment)" in out
    assert "[WARN] api config: '127.0.0.1#frag':4464 - invalid api_host (expected host or IP, not a URL query/fragment)" in out
    assert "[OK] api config: ::1:4464" in out
    assert "[OK] api config: [::1]:4464" in out


def test_doctor_check_server_skips_port_query_or_fragment_in_host(capsys) -> None:
    """Q25/Q27: check_server skips health check when api_host has embedded port, query, or fragment."""
    doctor.check_server("127.0.0.1:4464", "4464")
    doctor.check_server("127.0.0.1?x=1", "4464")
    doctor.check_server("127.0.0.1#frag", "4464")
    out = capsys.readouterr().out
    assert "[WARN] server: skipped health check - invalid api_host '127.0.0.1:4464' (expected host or IP without port; set the port in api_port)" in out
    assert "[WARN] server: skipped health check - invalid api_host '127.0.0.1?x=1' (expected host or IP, not a URL query/fragment)" in out
    assert "[WARN] server: skipped health check - invalid api_host '127.0.0.1#frag' (expected host or IP, not a URL query/fragment)" in out


def test_doctor_check_api_config_warns_on_malformed_brackets_in_host(capsys) -> None:
    """Q25/Q27: unmatched brackets or bracketed non-IPv6 api_host warns; valid IPv6 stays OK."""
    class FakeConfigMgr:
        def __init__(self, cfg: dict):
            self._cfg = cfg

        def get_all_config(self) -> dict:
            return self._cfg

    doctor.check_api_config(FakeConfigMgr({"api_host": "[::1", "api_port": "4464"}))
    doctor.check_api_config(FakeConfigMgr({"api_host": "127.0.0.1]", "api_port": "4464"}))
    doctor.check_api_config(FakeConfigMgr({"api_host": "[not-ipv6]", "api_port": "4464"}))
    doctor.check_api_config(FakeConfigMgr({"api_host": "[127.0.0.1]", "api_port": "4464"}))
    doctor.check_api_config(FakeConfigMgr({"api_host": "[2001:db8::1]", "api_port": "4464"}))
    doctor.check_api_config(FakeConfigMgr({"api_host": "::1", "api_port": "4464"}))
    out = capsys.readouterr().out
    assert "[WARN] api config: '[::1':4464 - invalid api_host (malformed IPv6 brackets in api_host)" in out
    assert "[WARN] api config: '127.0.0.1]':4464 - invalid api_host (malformed IPv6 brackets in api_host)" in out
    assert "[WARN] api config: '[not-ipv6]':4464 - invalid api_host (invalid bracketed IPv6 literal in api_host)" in out
    assert "[WARN] api config: '[127.0.0.1]':4464 - invalid api_host (brackets are only valid for IPv6 literals in api_host)" in out
    assert "[OK] api config: [2001:db8::1]:4464" in out
    assert "[OK] api config: ::1:4464" in out


def test_doctor_check_server_skips_malformed_brackets_in_host(capsys) -> None:
    """Q25/Q27: check_server skips health check for unmatched or non-IPv6 bracketed api_host."""
    doctor.check_server("[::1", "4464")
    doctor.check_server("[127.0.0.1]", "4464")
    out = capsys.readouterr().out
    assert "[WARN] server: skipped health check - invalid api_host '[::1' (malformed IPv6 brackets in api_host)" in out
    assert "[WARN] server: skipped health check - invalid api_host '[127.0.0.1]' (brackets are only valid for IPv6 literals in api_host)" in out


def test_doctor_check_api_config_warns_on_both_invalid_host_and_port(capsys) -> None:
    """Q25/Q27: check_api_config reports both invalid api_host and invalid api_port in one pass."""
    class FakeConfigMgr:
        def __init__(self, cfg: dict):
            self._cfg = cfg

        def get_all_config(self) -> dict:
            return self._cfg

    doctor.check_api_config(FakeConfigMgr({"api_host": "http://127.0.0.1", "api_port": "99999"}))
    out = capsys.readouterr().out
    assert (
        "[WARN] api config: 'http://127.0.0.1':99999 - invalid api_host "
        "(expected host or IP, not a URL/path) and invalid api_port"
    ) in out
    assert "bare host or IP" in out
    assert "port between 1 and 65535" in out


def test_doctor_check_api_config_warns_on_non_string_host(capsys) -> None:
    """Q25/Q27: non-string api_host warns instead of silently coercing to str."""
    class FakeConfigMgr:
        def __init__(self, cfg: dict):
            self._cfg = cfg

        def get_all_config(self) -> dict:
            return self._cfg

    doctor.check_api_config(FakeConfigMgr({"api_host": True, "api_port": "4464"}))
    doctor.check_api_config(FakeConfigMgr({"api_host": 127, "api_port": "4464"}))
    doctor.check_api_config(FakeConfigMgr({"api_host": ["127.0.0.1"], "api_port": "99999"}))
    doctor.check_api_config(FakeConfigMgr({"api_host": None, "api_port": "4464"}))
    out = capsys.readouterr().out
    assert "[WARN] api config: 'True':4464 - invalid api_host (expected string host or IP, got bool)" in out
    assert "[WARN] api config: '127':4464 - invalid api_host (expected string host or IP, got int)" in out
    assert "[WARN] api config: \"['127.0.0.1']\":99999 - invalid api_host (expected string host or IP, got list) and invalid api_port" in out
    assert "[OK] api config: 0.0.0.0:4464" in out


def test_doctor_check_server_skips_non_string_host(monkeypatch, capsys) -> None:
    """Q25/Q27: check_server skips health check when api_host is non-string (symmetric with 5110c682)."""
    def _boom(*_args, **_kwargs):
        raise AssertionError("urlopen must not be called for non-string api_host")

    monkeypatch.setattr("urllib.request.urlopen", _boom)
    doctor.check_server(True, "4464")
    doctor.check_server(127, "4464")
    out = capsys.readouterr().out
    assert "[WARN] server: skipped health check - invalid api_host True (expected string host or IP, got bool)" in out
    assert "[WARN] server: skipped health check - invalid api_host 127 (expected string host or IP, got int)" in out


def test_doctor_rejects_non_digit_api_port(monkeypatch, capsys) -> None:
    """Q25/Q27: signed, underscored, or non-ASCII api_port strings are rejected in both checks."""
    class FakeConfigMgr:
        def __init__(self, cfg: dict):
            self._cfg = cfg

        def get_all_config(self) -> dict:
            return self._cfg

    def _boom(*_args, **_kwargs):
        raise AssertionError("urlopen must not be called for malformed api_port")

    monkeypatch.setattr("urllib.request.urlopen", _boom)
    for bad_port in ("+4464", "4_464", "４４６４"):
        doctor.check_api_config(FakeConfigMgr({"api_host": "127.0.0.1", "api_port": bad_port}))
        doctor.check_server("127.0.0.1", bad_port)
    out = capsys.readouterr().out
    for bad_port in ("+4464", "4_464", "４４６４"):
        assert f"[WARN] api config: 127.0.0.1:{bad_port} - invalid api_port" in out
        assert f"[WARN] server: skipped health check - invalid api_port {bad_port!r}" in out
    assert doctor._parse_valid_port("4464") == 4464
    assert doctor._parse_valid_port("0") is None
    assert doctor._parse_valid_port("65536") is None


def test_doctor_check_providers_warns_on_non_string_api_key(capsys) -> None:
    """Q25/Q27: non-string api_key warns as INVALID instead of coercing to str and reporting set."""
    class FakeProvider:
        def __init__(self, name: str, api_key):
            self.name = name
            self.api_key = api_key
            self.base_url = "https://example.com/v1"
            self.models = ["m1"]
            self.headers_template = {}

    class FakeTracker:
        def list_providers(self):
            return [
                FakeProvider("bool-key", True),
                FakeProvider("int-key", 12345),
                FakeProvider("list-key", ["sk-test"]),
                FakeProvider("ok-key", "sk-real"),
            ]

    doctor.check_providers(FakeTracker())
    out = capsys.readouterr().out
    assert "[WARN] provider: bool-key: models 1, key INVALID" in out
    assert "[WARN] provider: int-key: models 1, key INVALID" in out
    assert "[WARN] provider: list-key: models 1, key INVALID" in out
    assert "[OK] provider: ok-key: models 1, key set" in out
    assert "sk-real" not in out
    assert "sk-test" not in out
    assert "12345" not in out


def test_doctor_check_providers_warns_on_non_string_base_url(capsys) -> None:
    """Q25/Q27: non-string base_url warns with expected string instead of coercing to str."""
    class FakeProvider:
        def __init__(self, name: str, base_url):
            self.name = name
            self.api_key = "sk-real"
            self.base_url = base_url
            self.models = ["m1"]
            self.headers_template = {}

    class FakeTracker:
        def list_providers(self):
            return [
                FakeProvider("bool-url", True),
                FakeProvider("int-url", 443),
                FakeProvider("list-url", ["https://example.com/v1"]),
                FakeProvider("ok-url", "https://example.com/v1"),
            ]

    doctor.check_providers(FakeTracker())
    out = capsys.readouterr().out
    assert "[WARN] provider: bool-url: models 1, key set - invalid base_url True (expected string, got bool)" in out
    assert "[WARN] provider: int-url: models 1, key set - invalid base_url 443 (expected string, got int)" in out
    assert "[WARN] provider: list-url: models 1, key set - invalid base_url ['https://example.com/v1'] (expected string, got list)" in out
    assert "[OK] provider: ok-url: models 1, key set" in out


def test_doctor_check_providers_warns_on_non_string_opencode_session_header(capsys) -> None:
    """Q25/Q27: non-string x-opencode-session header value warns instead of coercing to str."""
    class FakeProvider:
        def __init__(self, name: str, headers_template):
            self.name = name
            self.api_key = "sk-real"
            self.base_url = "https://opencode.ai/zen/go/v1"
            self.models = ["m1"]
            self.headers_template = headers_template

    class FakeTracker:
        def list_providers(self):
            return [
                FakeProvider("bool-hdr", {"x-opencode-session": True}),
                FakeProvider("int-hdr", {"x-opencode-session": 12345}),
                FakeProvider("list-hdr", {"x-opencode-session": ["uuid-1"]}),
                FakeProvider("padded-ok", {"  X-OpenCode-Session  ": "8f14e45f-ceea-467a-9a3c-1d0e8f9a6c2b"}),
            ]

    doctor.check_providers(FakeTracker())
    out = capsys.readouterr().out
    assert "[WARN] provider: bool-hdr: models 1, key set - invalid x-opencode-session header (expected string, got bool)" in out
    assert "[WARN] provider: int-hdr: models 1, key set - invalid x-opencode-session header (expected string, got int)" in out
    assert "[WARN] provider: list-hdr: models 1, key set - invalid x-opencode-session header (expected string, got list)" in out
    # httpx rejects padded header names on the wire (Illegal header name), so
    # doctor now warns instead of reporting a false [OK].
    assert ("[WARN] provider: padded-ok: models 1, key set - "
            "invalid header name '  X-OpenCode-Session  ' in headers_template") in out
    assert "12345" not in out
    assert "uuid-1" not in out


def test_doctor_check_providers_warns_on_non_dict_headers_template(capsys) -> None:
    """Q25/Q27: non-dict headers_template on opencode.ai warns instead of silently passing."""
    class FakeProvider:
        def __init__(self, name: str, headers_template, base_url: str):
            self.name = name
            self.api_key = "sk-real"
            self.base_url = base_url
            self.models = ["m1"]
            self.headers_template = headers_template

    class FakeTracker:
        def list_providers(self):
            return [
                FakeProvider("str-hdr", "x-opencode-session: abc", "https://opencode.ai/zen/go/v1"),
                FakeProvider("list-hdr", [{"x-opencode-session": "abc"}], "https://opencode.ai/zen/go/v1"),
                FakeProvider("int-hdr", 42, "https://opencode.ai/zen/go/v1"),
                FakeProvider("none-hdr", None, "https://opencode.ai/zen/go/v1"),
                FakeProvider("other-non-dict", "not-a-dict", "https://example.com/v1"),
                FakeProvider("ok-hdr", {"x-opencode-session": "8f14e45f-ceea-467a-9a3c-1d0e8f9a6c2b"},
                             "https://opencode.ai/zen/go/v1"),
            ]

    doctor.check_providers(FakeTracker())
    out = capsys.readouterr().out
    assert "[WARN] provider: str-hdr: models 1, key set - invalid headers_template (expected dict, got str)" in out
    assert "[WARN] provider: list-hdr: models 1, key set - invalid headers_template (expected dict, got list)" in out
    assert "[WARN] provider: int-hdr: models 1, key set - invalid headers_template (expected dict, got int)" in out
    assert "[WARN] provider: none-hdr: models 1, key set - missing x-opencode-session header" in out
    assert "[WARN] provider: other-non-dict: models 1, key set - missing x-opencode-session header" not in out
    assert "[WARN] provider: other-non-dict: models 1, key set - invalid headers_template (expected dict, got str)" in out
    assert "dict(headers_template) on every request" in out
    assert "[OK] provider: ok-hdr: models 1, key set" in out


def test_doctor_check_providers_warns_on_non_dict_headers_template_custom_endpoint(capsys) -> None:
    """Q25/Q27: non-dict headers_template breaks dict(headers_template) on ANY provider."""
    class FakeProvider:
        def __init__(self, name: str, headers_template, api_key: str = "sk-real", models=None):
            self.name = name
            self.api_key = api_key
            self.base_url = "https://example.com/v1"
            self.models = ["m1"] if models is None else models
            self.headers_template = headers_template

    class FakeTracker:
        def list_providers(self):
            return [
                FakeProvider("str-hdr", "X-Api-Key: abc"),
                FakeProvider("list-hdr", [{"X-Api-Key": "abc"}]),
                FakeProvider("int-hdr", 42),
                FakeProvider("none-hdr", None),
                FakeProvider("no-key-bad-hdr", "X-Api-Key: abc", api_key=""),
                FakeProvider("no-models-bad-hdr", "X-Api-Key: abc", models=[]),
                FakeProvider("ok-hdr", {"X-Api-Key": "abc"}),
            ]

    doctor.check_providers(FakeTracker())
    out = capsys.readouterr().out
    for name, kind in (("str-hdr", "str"), ("list-hdr", "list"), ("int-hdr", "int")):
        assert (f"[WARN] provider: {name}: models 1, key set - "
                f"invalid headers_template (expected dict, got {kind})") in out
    assert "[OK] provider: none-hdr: models 1, key set" in out
    assert "[WARN] provider: no-key-bad-hdr: models 1, key MISSING - invalid headers_template (expected dict, got str)" in out
    assert "[WARN] provider: no-models-bad-hdr: models 0, key set - invalid headers_template (expected dict, got str)" in out
    assert "dict(headers_template) on every request" in out
    assert "[OK] provider: ok-hdr: models 1, key set" in out


def test_doctor_reports_key_and_session_header_together(capsys) -> None:
    """Q25/Q27: opencode.ai missing key must not hide the missing x-opencode-session header."""
    class FakeProvider:
        def __init__(self, name: str, models, api_key, headers_template):
            self.name = name
            self.models = models
            self.api_key = api_key
            self.base_url = "https://opencode.ai/zen/go/v1"
            self.headers_template = headers_template

    class FakeTracker:
        def list_providers(self):
            return [
                FakeProvider("no-key-no-hdr", ["m1"], "", {}),
                FakeProvider("no-models-bad-hdr", [], "sk-real", "x-opencode-session: <uuid>"),
                FakeProvider("no-key-ok-hdr", ["m1"], "", {"x-opencode-session": "00000000-0000-4000-8000-000000000000"}),
            ]

    doctor.check_providers(FakeTracker())
    out = capsys.readouterr().out
    assert ("[WARN] provider: no-key-no-hdr: models 1, key MISSING - "
            "missing x-opencode-session header") in out
    assert "set the API key and headers_template {'x-opencode-session': '<uuid>'}" in out
    assert ("[WARN] provider: no-models-bad-hdr: models 0, key set - "
            "invalid headers_template (expected dict, got str)") in out
    assert "register at least one model" in out
    line = next(l for l in out.splitlines() if "no-key-ok-hdr:" in l)
    assert line.strip() == "[WARN] provider: no-key-ok-hdr: models 1, key MISSING"
    assert "sk-real" not in out










def test_doctor_check_bootstrap_warns_on_unknown_key_value_lines(tmp_path, monkeypatch, capsys) -> None:
    """Q25/Q27: `admin=...`/`secret=...` looks like '2 lines' but the documented
    `grep '^password='` extraction returns empty (401); never print the shape's values."""
    cred = tmp_path / "bootstrap-admin-password"
    cred.write_text("admin=admin-value-never-printed\nsecret=PASSWORD-NEVER-PRINTED\n", encoding="utf-8")
    cred.chmod(0o600)
    monkeypatch.setattr(doctor, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(doctor, "BOOTSTRAP_FILE", cred)

    doctor.check_bootstrap_credential()
    out = capsys.readouterr().out
    assert "[WARN] admin credential:" in out
    assert "missing username= and password= lines" in out
    assert "PASSWORD-NEVER-PRINTED" not in out
    assert "admin-value-never-printed" not in out


def test_doctor_check_bootstrap_warns_on_bare_line_beside_password(tmp_path, monkeypatch, capsys) -> None:
    """Q25/Q27: a bare line mixed with key=value lines must not be reported [OK]."""
    cred = tmp_path / "bootstrap-admin-password"
    cred.write_text("username=admin\nPASSWORD-NEVER-PRINTED\npassword=OTHER-NEVER-PRINTED\n", encoding="utf-8")
    cred.chmod(0o600)
    monkeypatch.setattr(doctor, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(doctor, "BOOTSTRAP_FILE", cred)

    doctor.check_bootstrap_credential()
    out = capsys.readouterr().out
    assert "[WARN] admin credential:" in out
    assert "unexpected bare line alongside key=value lines" in out
    assert "PASSWORD-NEVER-PRINTED" not in out
    assert "OTHER-NEVER-PRINTED" not in out


def test_doctor_fails_on_mixed_db_encryption_modes(tmp_path, monkeypatch, capsys) -> None:
    """Q25/Q27: one plain-text DB and one encrypted DB cannot be opened with a
    single mode, so doctor must fail loudly instead of reporting [OK]."""
    plain = tmp_path / "cognithor.db"
    cipher = tmp_path / "cognithor_logs.db"
    plain.write_bytes(b"SQLite format 3\x00" + b"\x00" * 32)
    cipher.write_bytes(b"encrypted-payload-not-sqlite-magic")
    monkeypatch.setattr(doctor, "DB_FILES", [plain, cipher])

    assert doctor.check_databases() is False
    out = capsys.readouterr().out
    assert "[FAIL] databases" in out
    assert "mixed encryption modes" in out
    assert "cognithor.db plain-text" in out
    assert "cognithor_logs.db encrypted" in out
    assert "python -m secure_db_service.encrypt" in out

    # Symmetric order (main encrypted, logs plain-text) must also fail.
    monkeypatch.setattr(doctor, "DB_FILES", [cipher, plain])
    assert doctor.check_databases() is False
    assert "mixed encryption modes" in capsys.readouterr().out

    # Matching modes stay [OK].
    plain.write_bytes(b"encrypted-payload-too")
    assert doctor.check_databases() is True
    out_ok = capsys.readouterr().out
    assert "[OK] databases" in out_ok
    assert "mixed encryption modes" not in out_ok


def test_doctor_warns_on_enabled_app_missing_from_apps_dir(tmp_path, monkeypatch, capsys) -> None:
    """Q25/Q27: an enabled app with no handler.py in apps/ fails at runtime;
    doctor must warn instead of reporting a clean [OK] agent."""
    from types import SimpleNamespace

    apps_dir = tmp_path / "apps"
    (apps_dir / "read_from_file").mkdir(parents=True)
    (apps_dir / "read_from_file" / "handler.py").write_text("", encoding="utf-8")
    monkeypatch.setattr(doctor, "APPS_DIR", apps_dir)

    class FakeAgent:
        name = "agent"
        agent_id = "a1"
        model_ref = "opencode-go::hy4-flash"
        context_window = 1_000_000
        max_past_actions = 128

    class FakeAgents:
        def list_agents(self):
            return [FakeAgent()]

    class FakeApps:
        def list_enabled_agent_apps(self, _agent_id):
            return [SimpleNamespace(app_id="read_from_file"),
                    SimpleNamespace(app_id="stale_removed_app")]

    doctor.check_agents(FakeAgents(), FakeApps(), tracker=None)
    out = capsys.readouterr().out
    assert "[WARN] agent: agent (a1):" in out
    assert "unknown app(s) stale_removed_app (not installed in apps/)" in out
    assert "disable/remove stale apps or reinstall to restore missing apps" in out

    # Only installed apps stay [OK].
    class FakeAppsOk:
        def list_enabled_agent_apps(self, _agent_id):
            return ["read_from_file"]

    doctor.check_agents(FakeAgents(), FakeAppsOk(), tracker=None)
    out_ok = capsys.readouterr().out
    assert "[OK] agent: agent (a1):" in out_ok
    assert "unknown app(s)" not in out_ok


def test_doctor_ignores_blank_or_non_string_app_ids(tmp_path, monkeypatch, capsys) -> None:
    """Q25/Q27: malformed enabled-app rows do not crash doctor or add false warnings."""
    from types import SimpleNamespace

    apps_dir = tmp_path / "apps"
    (apps_dir / "read_from_file").mkdir(parents=True)
    (apps_dir / "read_from_file" / "handler.py").write_text("", encoding="utf-8")
    monkeypatch.setattr(doctor, "APPS_DIR", apps_dir)

    class FakeAgent:
        name = "agent"
        agent_id = "a1"
        model_ref = "opencode-go::hy4-flash"
        context_window = 1_000_000
        max_past_actions = 128

    class FakeAgents:
        def list_agents(self):
            return [FakeAgent()]

    class FakeApps:
        def list_enabled_agent_apps(self, _agent_id):
            return [SimpleNamespace(app_id="  "), None, 42, "read_from_file"]

    doctor.check_agents(FakeAgents(), FakeApps(), tracker=None)
    out = capsys.readouterr().out
    assert "[OK] agent: agent (a1):" in out
    assert "unknown app(s)" not in out


def test_doctor_reports_malformed_models_shape_with_fix_hint(capsys) -> None:
    """Q25/Q27: a bare-string or int models field is reported as corrupt, not as 'register a model'."""
    class FakeProvider:
        def __init__(self, name: str, models):
            self.name = name
            self.models = models
            self.api_key = "real-key"
            self.base_url = "https://example.invalid/v1"
            self.headers_template = {}

    class FakeTracker:
        def list_providers(self):
            return [
                FakeProvider("str-models", "model-a"),
                FakeProvider("int-models", 42),
                FakeProvider("empty-list", []),
            ]

    doctor.check_providers(FakeTracker())
    out = capsys.readouterr().out
    assert "[WARN] provider: str-models: models 0, key set - malformed models (expected dict or list, got str)" in out
    assert "[WARN] provider: int-models: models 0, key set - malformed models (expected dict or list, got int)" in out
    assert "fix the provider's models field to a dict or list of model names" in out
    assert "[WARN] provider: empty-list: models 0, key set" in out
    assert "register at least one model on the provider" in out


def test_doctor_pinpoints_malformed_provider_models_json(capsys) -> None:
    """Q25/Q27: raw providers.models corruption is attributed to the provider row."""
    class FakeSvc:
        def query(self, _sql):
            return [
                {"name": "good-dict", "models": '{"hy4-flash": "hy4-flash"}'},
                {"name": "good-list", "models": '["hy4-flash"]'},
                {"name": "empty", "models": ""},
                {"name": "scalar-row", "models": "42"},
                {"name": "bare-string-row", "models": "hy4-flash"},
            ]

    doctor.check_provider_models_column(FakeSvc())
    out = capsys.readouterr().out
    assert "[WARN] provider data: scalar-row: models must be a JSON dict or list, got int;" in out
    assert "bare-string-row: malformed models JSON (expected a dict or list)" in out
    assert "good-dict" not in out
    assert "good-list" not in out
    assert "empty" not in out
    assert "fix the provider's models field" in out


def test_doctor_pinpoints_malformed_provider_active_models_json(capsys) -> None:
    """Q25/Q27: bad active_models JSON is a false [OK] today - get_active_provider() skips it."""
    class FakeSvc:
        def query(self, _sql):
            return [
                {"name": "good", "models": '{"hy4-flash": "hy4-flash"}',
                 "active_models": '{"hy4-flash": true}'},
                {"name": "bare-str", "models": '{"hy4-flash": "hy4-flash"}',
                 "active_models": "hy4-flash"},
                {"name": "bad-json", "models": '{"hy4-flash": "hy4-flash"}',
                 "active_models": "{oops"},
                {"name": "int-row", "models": '{"hy4-flash": "hy4-flash"}',
                 "active_models": "42"},
                {"name": "non-bool", "models": '{"hy4-flash": "hy4-flash"}',
                 "active_models": '{"hy4-flash": "yes"}'},
                {"name": "empty", "models": '{"hy4-flash": "hy4-flash"}',
                 "active_models": ""},
            ]

    doctor.check_provider_models_column(FakeSvc())
    out = capsys.readouterr().out
    assert "bare-str: malformed active_models JSON (expected a JSON object)" in out
    assert "bad-json: malformed active_models JSON (expected a JSON object)" in out
    assert "int-row: active_models must be a JSON object, got int" in out
    assert "non-bool: active_models values must be booleans ('hy4-flash' is str)" in out
    assert "fix the provider's active_models JSON object" in out
    assert "get_active_provider() skips it" in out
    assert "[OK]" not in out
    assert "good" not in out
    assert "empty" not in out


def test_doctor_reports_both_models_and_active_models_problems(capsys) -> None:
    """Q25/Q27: both corrupted columns on one provider are reported with both fix hints."""
    class FakeSvc:
        def query(self, _sql):
            return [{"name": "both-bad", "models": "42", "active_models": "42"}]

    doctor.check_provider_models_column(FakeSvc())
    out = capsys.readouterr().out
    assert "both-bad: models must be a JSON dict or list, got int" in out
    assert "both-bad: active_models must be a JSON object, got int" in out
    assert "fix the provider's models field" in out
    assert "fix the provider's active_models JSON object" in out


def _provider_auth_fixture(name, auth_type, auth_header_name=None):
    class P:
        def __init__(self):
            self.name = name
            self.models = {"hy4-flash": "hy4-flash"}
            self.api_key = "DUMMY-KEY-NEVER-PRINTED"
            self.base_url = "https://example.invalid/v1"
            self.headers_template = {}
            self.auth_type = auth_type
            self.auth_header_name = auth_header_name

    class FakeTracker:
        def list_providers(self):
            return [P()]

    return FakeTracker()


def test_doctor_warns_on_invalid_provider_auth_type(capsys) -> None:
    """Q25/Q27: an unsupported auth_type sends no Authorization header yet reported [OK]."""
    doctor.check_providers(_provider_auth_fixture("basic-auth", "basic"))
    out = capsys.readouterr().out
    assert "[WARN] provider: basic-auth: models 1, key set - invalid auth_type 'basic'" in out
    assert "set auth_type to 'bearer'" in out
    assert "[OK]" not in out


def test_doctor_warns_on_non_string_provider_auth_type(capsys) -> None:
    doctor.check_providers(_provider_auth_fixture("int-auth", 123))
    out = capsys.readouterr().out
    assert "[WARN] provider: int-auth: models 1, key set - invalid auth_type 123" in out
    assert "set auth_type to 'bearer'" in out


def test_doctor_warns_on_invalid_auth_header_name(capsys) -> None:
    doctor.check_providers(_provider_auth_fixture("bad-hdr", "header", "Bad Name: x"))
    out = capsys.readouterr().out
    assert "[WARN] provider: bad-hdr: models 1, key set - invalid auth_header_name" in out
    assert "valid auth_header_name" in out


def test_doctor_accepts_valid_auth_types(capsys) -> None:
    doctor.check_providers(_provider_auth_fixture("bearer-ok", "bearer"))
    doctor.check_providers(_provider_auth_fixture("header-ok", "header", "x-api-key"))
    doctor.check_providers(_provider_auth_fixture("none-ok", "none"))
    out = capsys.readouterr().out
    assert out.count("[OK] provider:") == 3
    assert "[WARN]" not in out


def test_doctor_warns_on_blocked_endpoint_path(capsys) -> None:
    """Q25/Q27: off-host endpoint_path fails every chat yet used to report [OK]."""
    class FakeProvider:
        def __init__(self, name: str, base_url: str, endpoint_path):
            self.name = name
            self.api_key = "sk-real"
            self.base_url = base_url
            self.endpoint_path = endpoint_path
            self.models = ["m1"]
            self.headers_template = {}

    class FakeTracker:
        def __init__(self, providers):
            self.providers = providers

        def list_providers(self):
            return self.providers

    doctor.check_providers(FakeTracker([
        FakeProvider("off-host", "https://example.com/v1",
                     "https://evil.example.com/chat/completions"),
        FakeProvider("plain-http", "https://example.com/v1",
                     "http://example.com/chat/completions"),
        FakeProvider("same-host-ok", "https://example.com/v1",
                     "https://example.com/v1/chat/completions"),
        FakeProvider("relative-ok", "https://example.com/v1", "/chat/completions"),
    ]))
    out = capsys.readouterr().out
    assert "[WARN] provider: off-host: models 1, key set - Absolute endpoint_path must target the configured base_url host" in out
    assert "[WARN] provider: plain-http: models 1, key set - Absolute endpoint_path must use https" in out
    assert "fix the Endpoint path in cognithor -i -> Provider Management" in out
    assert "[OK] provider: same-host-ok: models 1, key set" in out
    assert "[OK] provider: relative-ok: models 1, key set" in out


def _body_template_fixture(name, body_template):
    class P:
        def __init__(self):
            self.name = name
            self.models = {"hy4-flash": "hy4-flash"}
            self.api_key = "DUMMY-KEY-NEVER-PRINTED"
            self.base_url = "https://example.invalid/v1"
            self.headers_template = {}
            self.body_template = body_template

    record = P()

    class FakeTracker:
        def list_providers(self):
            return [record]

    return FakeTracker()


@pytest.mark.parametrize("name,template,expected", [
    ("unknown-placeholder",
     '{"model": "${model}", "messages": ${messages_json}, "x": "$UNKNOWN"}',
     "unknown body_template placeholder 'UNKNOWN'"),
    ("bad-syntax",
     '{"model": "${model", "messages": ${messages_json}}',
     "invalid body_template syntax"),
    ("bad-json",
     '{"model": "${model}", "messages": ${messages_json},}',
     "body_template does not render to valid JSON"),
    ("json-list",
     '[{"model": "${model}"}]',
     "body_template must render to a JSON object, got list"),
    ("json-string",
     '"${model}"',
     "body_template must render to a JSON object, got str"),
    ("json-number",
     '42',
     "body_template must render to a JSON object, got int"),
    ("json-null",
     'null',
     "body_template must render to a JSON object, got NoneType"),
    ("empty", "", "empty body_template"),
    ("non-string", {"model": "${model}"}, "invalid body_template (expected string, got dict)"),
])
def test_doctor_warns_on_body_template_that_breaks_every_chat(capsys, name, template, expected):
    """Q25/Q27: Template.substitute + json.loads failure used to report [OK]."""
    doctor.check_providers(_body_template_fixture(name, template))
    out = capsys.readouterr().out
    assert f"[WARN] provider: {name}: models 1, key set - {expected}" in out
    assert "fix body_template in cognithor -i -> Provider Management" in out
    assert "[OK]" not in out


def test_doctor_accepts_valid_body_templates(capsys) -> None:
    doctor.check_providers(_body_template_fixture(
        "openai-ok", '{"model": "${model}", "messages": ${messages_json}, '
                     '"temperature": ${temperature}, "max_tokens": ${max_tokens}}'))
    doctor.check_providers(_body_template_fixture(
        "anthropic-ok", '{"model": "${model}", "system": "${system_prompt}", '
                        '"messages": ${messages_json}, "max_tokens": ${max_tokens}}'))
    out = capsys.readouterr().out
    assert out.count("[OK] provider:") == 2
    assert "[WARN]" not in out


def test_doctor_reports_body_and_auth_problems_together(capsys) -> None:
    tracker = _body_template_fixture("both-bad", '{"x": "$NOPE"}')
    p = tracker.list_providers()[0]
    p.auth_type = "basic"
    doctor.check_providers(tracker)
    out = capsys.readouterr().out
    assert "invalid auth_type 'basic'" in out
    assert "unknown body_template placeholder 'NOPE'" in out
    assert "set auth_type to 'bearer'" in out
    assert "fix body_template" in out


def _headers_entry_fixture(name: str, headers_template):
    class FakeProvider:
        def __init__(self):
            self.name = name
            self.api_key = "sk-real"
            self.base_url = "https://example.com/v1"
            self.models = ["m1"]
            self.headers_template = headers_template
            self.body_template = None
            self.auth_type = "bearer"
            self.auth_header_name = None
            self.endpoint_path = "/chat/completions"

    class FakeTracker:
        def list_providers(self):
            return [FakeProvider()]

    return FakeTracker()


@pytest.mark.parametrize("name,headers,expected", [
    ("bad-name", {"Bad Name": "x"}, "invalid header name 'Bad Name' in headers_template"),
    ("padded-name", {"  X-Probe  ": "x"}, "invalid header name '  X-Probe  ' in headers_template"),
    ("crlf-value", {"X-Probe": "a\nb"},
     "invalid value for headers_template header 'X-Probe' (CR/LF/control character in header value)"),
    ("int-value", {"X-Probe": 123},
     "invalid value for headers_template header 'X-Probe' (expected str, got int)"),
    ("none-value", {"X-Probe": None},
     "invalid value for headers_template header 'X-Probe' (expected str, got NoneType)"),
    ("zwsp-value", {"X-Probe": "abc\u200bdef"},
     "invalid value for headers_template header 'X-Probe' (non-ASCII character in header value)"),
    ("endash-value", {"X-Probe": "a\u2013b"},
     "invalid value for headers_template header 'X-Probe' (non-ASCII character in header value)"),
    ("nbsp-value", {"X-Probe": "a\u00a0b"},
     "invalid value for headers_template header 'X-Probe' (non-ASCII character in header value)"),
    ("latin1-value", {"X-Probe": "caf\xe9"},
     "invalid value for headers_template header 'X-Probe' (non-ASCII character in header value)"),
])
def test_doctor_warns_on_bad_headers_template_entries(capsys, name, headers, expected):
    """Q25/Q27: httpx rejects bad header names/values before HTTP; doctor used to [OK]."""
    doctor.check_providers(_headers_entry_fixture(name, headers))
    out = capsys.readouterr().out
    assert f"[WARN] provider: {name}: models 1, key set - {expected}" in out
    assert "fix headers_template in cognithor -i -> Provider Management" in out
    assert "[OK]" not in out
    for val in headers.values():
        if isinstance(val, str) and len(val) > 1:
            assert val not in out


def test_doctor_accepts_valid_headers_template_entries(capsys) -> None:
    doctor.check_providers(_headers_entry_fixture(
        "hdrs-ok", {"X-Probe": "abc", "x-opencode-session": "8f14e45f-ceea-467a-9a3c-1d0e8f9a6c2b",
                    "X-Bytes": b"abc\x80def"}))
    out = capsys.readouterr().out
    assert "[OK] provider: hdrs-ok: models 1, key set" in out
    assert "[WARN]" not in out


def _rcp_fixture(name: str, response_content_path):
    class FakeProvider:
        def __init__(self):
            self.name = name
            self.api_key = "sk-real"
            self.base_url = "https://example.com/v1"
            self.models = ["m1"]
            self.headers_template = {}
            self.body_template = None
            self.auth_type = "bearer"
            self.auth_header_name = None
            self.endpoint_path = "/chat/completions"
            self.response_content_path = response_content_path

    class FakeTracker:
        def list_providers(self):
            return [FakeProvider()]

    return FakeTracker()


@pytest.mark.parametrize("name,path,expected", [
    ("rcp-none", None, "missing response_content_path (expected a dot-notation path)"),
    ("rcp-empty", "", "empty response_content_path (expected a dot-notation path)"),
    ("rcp-space", "   ", "empty response_content_path (expected a dot-notation path)"),
    ("rcp-int", 123, "invalid response_content_path (expected str, got int)"),
    ("rcp-double-dot", "choices..message.content",
     "malformed response_content_path 'choices..message.content' (empty segment or surrounding whitespace)"),
    ("rcp-leading-dot", ".choices.0.message.content",
     "malformed response_content_path '.choices.0.message.content' (empty segment or surrounding whitespace)"),
    ("rcp-padded", " choices.0.message.content ",
     "malformed response_content_path ' choices.0.message.content ' (empty segment or surrounding whitespace)"),
])
def test_doctor_warns_on_bad_response_content_path(capsys, name, path, expected):
    """Q25/Q27: bad response_content_path silently yields empty content or crashes."""
    doctor.check_providers(_rcp_fixture(name, path))
    out = capsys.readouterr().out
    assert f"[WARN] provider: {name}: models 1, key set - {expected}" in out
    assert "set response_content_path to a dot-notation path" in out
    assert "[OK]" not in out


@pytest.mark.parametrize("path", [
    "choices.0.message.content",
    "content.0.text",
    "message.content",
])
def test_doctor_accepts_valid_response_content_path(capsys, path):
    doctor.check_providers(_rcp_fixture("rcp-ok", path))
    out = capsys.readouterr().out
    assert "[OK] provider: rcp-ok: models 1, key set" in out
    assert "[WARN]" not in out


def _usage_path_fixture(name: str, **paths):
    class FakeProvider:
        def __init__(self):
            self.name = name
            self.api_key = "sk-real"
            self.base_url = "https://example.com/v1"
            self.models = ["m1"]
            self.headers_template = {}
            self.body_template = None
            self.auth_type = "bearer"
            self.auth_header_name = None
            self.endpoint_path = "/chat/completions"
            self.response_content_path = "choices.0.message.content"
            for field in (
                "response_usage_input_path",
                "response_usage_output_path",
                "response_usage_cost_path",
            ):
                setattr(self, field, paths.get(field, None))

    class FakeTracker:
        def list_providers(self):
            return [FakeProvider()]

    return FakeTracker()


@pytest.mark.parametrize("name,kwargs,expected", [
    ("up-int", {"response_usage_input_path": 123},
     "invalid response_usage_input_path (expected str, got int)"),
    ("up-space", {"response_usage_output_path": "   "},
     "empty response_usage_output_path (whitespace-only)"),
    ("up-double-dot", {"response_usage_input_path": "usage..prompt_tokens"},
     "malformed response_usage_input_path 'usage..prompt_tokens' (empty segment or surrounding whitespace)"),
    ("up-padded", {"response_usage_cost_path": " usage.cost "},
     "malformed response_usage_cost_path ' usage.cost ' (empty segment or surrounding whitespace)"),
    ("up-leading-dot", {"response_usage_output_path": ".usage.completion_tokens"},
     "malformed response_usage_output_path '.usage.completion_tokens' (empty segment or surrounding whitespace)"),
])
def test_doctor_warns_on_bad_response_usage_paths(capsys, name, kwargs, expected):
    """Q25/Q27: bad response_usage_*_path crashes or silently records 0 tokens/cost."""
    doctor.check_providers(_usage_path_fixture(name, **kwargs))
    out = capsys.readouterr().out
    assert f"[WARN] provider: {name}: models 1, key set - {expected}" in out
    assert "set response_usage_input_path / response_usage_output_path" in out
    assert "[OK]" not in out


@pytest.mark.parametrize("kwargs", [
    {},
    {"response_usage_input_path": "", "response_usage_output_path": None},
    {
        "response_usage_input_path": "usage.prompt_tokens",
        "response_usage_output_path": "usage.completion_tokens",
        "response_usage_cost_path": "usage.cost",
    },
])
def test_doctor_accepts_valid_or_empty_response_usage_paths(capsys, kwargs):
    doctor.check_providers(_usage_path_fixture("up-ok", **kwargs))
    out = capsys.readouterr().out
    assert "[OK] provider: up-ok: models 1, key set" in out
    assert "[WARN]" not in out


def _timeout_fixture(name: str, timeout_seconds):
    class FakeProvider:
        def __init__(self):
            self.name = name
            self.api_key = "sk-real"
            self.base_url = "https://example.com/v1"
            self.models = ["m1"]
            self.headers_template = {}
            self.body_template = None
            self.auth_type = "bearer"
            self.auth_header_name = None
            self.endpoint_path = "/chat/completions"
            self.response_content_path = "choices.0.message.content"
            self.timeout_seconds = timeout_seconds

    class FakeTracker:
        def list_providers(self):
            return [FakeProvider()]

    return FakeTracker()


@pytest.mark.parametrize("name,val,expected", [
    ("to-str", "abc",
     "invalid timeout_seconds 'abc' (expected int, got str; silently falls back to 60)"),
    ("to-bool", True,
     "invalid timeout_seconds True (expected int, got bool; silently falls back to 60)"),
    ("to-zero", 0,
     "invalid timeout_seconds 0 (must be >= 1; silently clamped to 1)"),
    ("to-neg", -5,
     "invalid timeout_seconds -5 (must be >= 1; silently clamped to 1)"),
    ("to-high", 300,
     "timeout_seconds 300 exceeds max 120 (silently clamped to 120)"),
])
def test_doctor_warns_on_invalid_or_clamped_timeout_seconds(capsys, name, val, expected):
    """Q25/Q27: invalid or out-of-range timeout_seconds silently falls back or clamps."""
    doctor.check_providers(_timeout_fixture(name, val))
    out = capsys.readouterr().out
    assert f"[WARN] provider: {name}: models 1, key set - {expected}" in out
    assert "set timeout_seconds to an integer between 1 and 120" in out
    assert "[OK]" not in out


@pytest.mark.parametrize("val", [None, 1, 60, 120])
def test_doctor_accepts_valid_timeout_seconds(capsys, val):
    doctor.check_providers(_timeout_fixture("to-ok", val))
    out = capsys.readouterr().out
    assert "[OK] provider: to-ok: models 1, key set" in out
    assert "[WARN]" not in out


def _streaming_fixture(name: str, is_streaming):
    class FakeProvider:
        def __init__(self):
            self.name = name
            self.api_key = "sk-real"
            self.base_url = "https://example.com/v1"
            self.models = ["m1"]
            self.headers_template = {}
            self.body_template = None
            self.auth_type = "bearer"
            self.auth_header_name = None
            self.endpoint_path = "/chat/completions"
            self.response_content_path = "choices.0.message.content"
            self.timeout_seconds = 60
            self.is_streaming = is_streaming

    class FakeTracker:
        def list_providers(self):
            return [FakeProvider()]

    return FakeTracker()


@pytest.mark.parametrize("name,val,expected", [
    ("st-false-str", "false",
     "invalid is_streaming 'false' (expected bool, got str; truthy values silently enable NDJSON streaming)"),
    ("st-zero-str", "0",
     "invalid is_streaming '0' (expected bool, got str; truthy values silently enable NDJSON streaming)"),
    ("st-int", 2,
     "invalid is_streaming 2 (expected bool, got int; truthy values silently enable NDJSON streaming)"),
])
def test_doctor_warns_on_non_bool_is_streaming(capsys, name, val, expected):
    """Q25/Q27: non-bool is_streaming silently turns NDJSON streaming on."""
    doctor.check_providers(_streaming_fixture(name, val))
    out = capsys.readouterr().out
    assert f"[WARN] provider: {name}: models 1, key set - {expected}" in out
    assert "bool('false') silently enables NDJSON streaming" in out
    assert "[OK]" not in out


@pytest.mark.parametrize("val", [None, False, True])
def test_doctor_accepts_valid_is_streaming(capsys, val):
    doctor.check_providers(_streaming_fixture("st-ok", val))
    out = capsys.readouterr().out
    assert "[OK] provider: st-ok: models 1, key set" in out
    assert "[WARN]" not in out


@pytest.mark.parametrize("val", ["false", "0", 2])
def test_doctor_warns_on_corrupt_sqlite_is_streaming_column(capsys, val):
    class FakeSvc:
        def query(self, sql):
            return [{"name": "db-bad", "models": '["m1"]', "active_models": "{}", "is_streaming": val}]

    doctor.check_provider_models_column(FakeSvc())
    out = capsys.readouterr().out
    assert f"[WARN] provider data: db-bad: invalid is_streaming {val!r}" in out
    assert "bool() coerces non-empty strings like 'false' to True" in out


@pytest.mark.parametrize("val", [None, 0, 1, False, True])
def test_doctor_accepts_valid_sqlite_is_streaming_column(capsys, val):
    class FakeSvc:
        def query(self, sql):
            return [{"name": "db-ok", "models": '["m1"]', "active_models": "{}", "is_streaming": val}]

    doctor.check_provider_models_column(FakeSvc())
    out = capsys.readouterr().out
    assert out == ""


@pytest.mark.parametrize("override_field,override_val", [
    ("api_key", ""),
    ("response_content_path", ""),
    ("response_usage_input_path", "usage..prompt"),
    ("auth_type", "basic"),
    ("body_template", "{bad json"),
])
def test_doctor_preserves_is_streaming_hint_with_earlier_provider_warning(
    capsys, override_field, override_val
):
    """Q25/Q27: streaming_hint_suffix must not be dropped when earlier checks warn."""
    tracker = _streaming_fixture("combo-bad", "false")
    prov = tracker.list_providers()[0]
    setattr(prov, override_field, override_val)
    doctor.check_providers(tracker)
    out = capsys.readouterr().out
    assert "[WARN] provider: combo-bad:" in out
    assert "bool('false') silently enables NDJSON streaming" in out
    assert "[OK]" not in out


@pytest.mark.parametrize("override_field,override_val", [
    ("api_key", ""),
    ("models", []),
    ("headers_template", ["not-a-dict"]),
    ("base_url", "https://opencode.ai/zen/go/v1"),
])
def test_doctor_preserves_target_fix_hint_with_earlier_provider_warning(
    capsys, override_field, override_val
):
    """Q25/Q27: TARGET_FIX_HINT must not be dropped when earlier checks warn."""
    tracker = _streaming_fixture("target-combo-bad", False)
    prov = tracker.list_providers()[0]
    prov.endpoint_path = "https://other.example.com/v1/chat"
    setattr(prov, override_field, override_val)
    if override_field == "base_url":
        prov.headers_template = {}
    class _One:
        def list_providers(self):
            return [prov]
    doctor.check_providers(_One())
    out = capsys.readouterr().out
    assert "[WARN] provider: target-combo-bad:" in out
    assert "validate_provider_target rejects it on every chat" in out
    assert "[OK]" not in out


def test_doctor_target_only_keeps_ok_when_endpoint_path_valid(capsys):
    tracker = _streaming_fixture("target-ok", False)
    prov = tracker.list_providers()[0]
    prov.endpoint_path = "/chat/completions"
    class _One:
        def list_providers(self):
            return [prov]
    doctor.check_providers(_One())
    out = capsys.readouterr().out
    assert "[OK] provider: target-ok: models 1, key set" in out
    assert "[WARN]" not in out


@pytest.mark.parametrize("name,base_url,headers_template,expected_detail,expected_hint", [
    ("bad-url-opencode-session", "ftp://opencode.ai/zen/go/v1", {},
     "missing x-opencode-session header",
     "headers_template {'x-opencode-session': '<uuid>'}"),
    ("bad-url-headers-list", "not-a-url", ["bad"],
     "invalid headers_template (expected dict, got list)",
     "set headers_template to a JSON object of header name/value strings"),
    ("bad-url-type-headers-list", 12345, ["bad"],
     "invalid headers_template (expected dict, got list)",
     "set headers_template to a JSON object of header name/value strings"),
    ("bad-url-header-entry", "opencode.ai/zen/go/v1", {"bad name": "ok"},
     "missing x-opencode-session header",
     "headers_template {'x-opencode-session': '<uuid>'}"),
])
def test_doctor_preserves_extra_detail_and_header_hints_on_invalid_base_url(
    capsys, name, base_url, headers_template, expected_detail, expected_hint
):
    """Q25/Q27: invalid base_url branches must preserve extra_detail and session/headers hints."""
    tracker = _streaming_fixture(name, False)
    prov = tracker.list_providers()[0]
    prov.base_url = base_url
    prov.headers_template = headers_template

    class _One:
        def list_providers(self):
            return [prov]

    doctor.check_providers(_One())
    out = capsys.readouterr().out
    assert f"[WARN] provider: {name}:" in out
    assert expected_detail in out
    assert expected_hint in out
    assert "[OK]" not in out


@pytest.mark.parametrize("row,expected_substr", [
    (
        {"name": "null-active-bad-stream", "models": '{"m": "m"}', "active_models": None, "is_streaming": "false"},
        "invalid is_streaming 'false'",
    ),
    (
        {"name": "empty-active-bad-stream", "models": '{"m": "m"}', "active_models": "   ", "is_streaming": "yes"},
        "invalid is_streaming 'yes'",
    ),
    (
        {"name": "bad-active-bad-stream", "models": '{"m": "m"}', "active_models": "{not-json", "is_streaming": 2},
        "invalid is_streaming 2",
    ),
    (
        {"name": "missing-active-bad-stream", "models": '{"m": "m"}', "is_streaming": "false"},
        "invalid is_streaming 'false'",
    ),
])
def test_doctor_provider_models_column_still_checks_is_streaming_without_active_models(
    capsys, row, expected_substr
):
    """Q25/Q27: null/empty/malformed/missing active_models must not skip is_streaming check."""
    class _Svc:
        def query(self, sql):
            return [row]

    doctor.check_provider_models_column(_Svc())
    out = capsys.readouterr().out
    assert "[WARN] provider data:" in out
    assert expected_substr in out
    assert doctor.IS_STREAMING_HINT in out
    assert "[OK]" not in out


def test_doctor_provider_models_column_valid_row_with_null_active_models_is_quiet(capsys):
    class _Svc:
        def query(self, sql):
            return [{"name": "ok-row", "models": '{"m": "m"}', "active_models": None, "is_streaming": 0}]

    doctor.check_provider_models_column(_Svc())
    out = capsys.readouterr().out
    assert out == ""


@pytest.mark.parametrize("raw_headers,expected_substr", [
    ("{not-json", "malformed headers_template JSON (expected a JSON object)"),
    ("[\"x-foo\"]", "headers_template must be a JSON object, got list"),
    ("\"x-foo\"", "headers_template must be a JSON object, got str"),
    ("123", "headers_template must be a JSON object, got int"),
])
def test_doctor_provider_models_column_flags_bad_headers_template_json(
    capsys, raw_headers, expected_substr
):
    """Q25/Q27: malformed or non-object headers_template JSON crashes Tracker._row_to_record."""
    class _Svc:
        def query(self, sql):
            return [{
                "name": "bad-hdr",
                "models": '{"m": "m"}',
                "active_models": '{}',
                "is_streaming": 0,
                "headers_template": raw_headers,
            }]

    doctor.check_provider_models_column(_Svc())
    out = capsys.readouterr().out
    assert "[WARN] provider data:" in out
    assert expected_substr in out
    assert doctor.HEADERS_ENTRY_HINT in out
    assert "[OK]" not in out


def test_doctor_provider_models_column_valid_headers_template_is_quiet(capsys):
    class _Svc:
        def query(self, sql):
            return [{
                "name": "ok-hdr",
                "models": '{"m": "m"}',
                "active_models": '{}',
                "is_streaming": 0,
                "headers_template": '{"x-opencode-session": "abc-123"}',
            }]

    doctor.check_provider_models_column(_Svc())
    out = capsys.readouterr().out
    assert out == ""


@pytest.mark.parametrize("raw_is_active,expected_substr", [
    ("false", "invalid is_active 'false'"),
    ("no", "invalid is_active 'no'"),
    (2, "invalid is_active 2"),
    (1.5, "invalid is_active 1.5"),
])
def test_doctor_provider_models_column_flags_non_boolean_is_active(
    capsys, raw_is_active, expected_substr
):
    """Q25/Q27: non-boolean is_active silently coerces to True via bool() in Tracker._row_to_record."""
    class _Svc:
        def query(self, sql):
            return [{
                "name": "bad-active-flag",
                "models": '{"m": "m"}',
                "active_models": '{}',
                "is_streaming": 0,
                "headers_template": '{}',
                "is_active": raw_is_active,
            }]

    doctor.check_provider_models_column(_Svc())
    out = capsys.readouterr().out
    assert "[WARN] provider data:" in out
    assert expected_substr in out
    assert doctor.IS_ACTIVE_HINT in out
    assert "[OK]" not in out


@pytest.mark.parametrize("raw_is_active", [0, 1, False, True, None])
def test_doctor_provider_models_column_valid_is_active_is_quiet(capsys, raw_is_active):
    class _Svc:
        def query(self, sql):
            return [{
                "name": "ok-active-flag",
                "models": '{"m": "m"}',
                "active_models": '{}',
                "is_streaming": 0,
                "headers_template": '{}',
                "is_active": raw_is_active,
            }]

    doctor.check_provider_models_column(_Svc())
    out = capsys.readouterr().out
    assert out == ""


@pytest.mark.parametrize("auth_type", ["bearer ", " bearer", "header\n", "none "])
def test_doctor_warns_on_padded_auth_type(capsys, auth_type) -> None:
    """Q25/Q27: endpoint/providers.py compares auth_type verbatim without .strip()."""
    tracker = _provider_auth_fixture("padded-auth", auth_type, "x-api-key")
    doctor.check_providers(tracker)
    out = capsys.readouterr().out
    assert "[WARN] provider: padded-auth:" in out
    assert f"invalid auth_type {auth_type!r}" in out
    assert doctor.AUTH_FIX_HINT in out
    assert "[OK]" not in out


@pytest.mark.parametrize("api_key,expected_substr", [
    ("sk-sentinel-nl\n", "CR/LF/control character"),
    ("sk-sentinel-crlf\r\n", "CR/LF/control character"),
    ("sk-sentinel-nul\x00", "CR/LF/control character"),
    (" sk-sentinel-pad ", "leading/trailing whitespace"),
])
def test_doctor_warns_on_api_key_whitespace_or_control_chars_without_leaking(
    capsys, api_key, expected_substr
) -> None:
    """Q25/Q27: endpoint/providers.py sends api_key verbatim in HTTP auth headers."""
    class _Prov:
        name = "bad-key-prov"
        models = {"m": "m"}
        api_key = None
        base_url = "https://example.invalid/v1"
        endpoint_path = "/chat/completions"
        headers_template = {}
        auth_type = "bearer"
        auth_header_name = None

    prov = _Prov()
    prov.api_key = api_key

    class _Tracker:
        def list_providers(self):
            return [prov]

    doctor.check_providers(_Tracker())
    out = capsys.readouterr().out
    assert "[WARN] provider: bad-key-prov:" in out
    assert expected_substr in out
    assert doctor.API_KEY_HINT in out
    assert "[OK]" not in out
    assert api_key.strip() not in out


def test_doctor_ignores_control_chars_in_api_key_when_auth_type_none(capsys) -> None:
    """When auth_type is 'none', api_key is not sent in auth headers."""
    class _Prov:
        name = "no-auth-prov"
        models = {"m": "m"}
        api_key = "sk-unused\n"
        base_url = "https://example.invalid/v1"
        endpoint_path = "/chat/completions"
        headers_template = {}
        auth_type = "none"
        auth_header_name = None

    class _Tracker:
        def list_providers(self):
            return [_Prov()]

    doctor.check_providers(_Tracker())
    out = capsys.readouterr().out
    assert "CR/LF/control character" not in out
    assert doctor.API_KEY_HINT not in out


@pytest.mark.parametrize("api_key", [
    "sk-sentinel\u2013endash",
    "sk-sentinel\u200bzwsp",
    "sk-sentinel\u00a0nbsp",
    "sk-sentinel\xe9latin1",
])
def test_doctor_warns_on_non_ascii_api_key_without_leaking(capsys, api_key) -> None:
    """Q25/Q27: httpx.Headers raises UnicodeEncodeError on non-ASCII api_key values."""
    class _Prov:
        name = "nonascii-key-prov"
        models = {"m": "m"}
        api_key = None
        base_url = "https://example.invalid/v1"
        endpoint_path = "/chat/completions"
        headers_template = {}
        auth_type = "bearer"
        auth_header_name = None

    prov = _Prov()
    prov.api_key = api_key

    class _Tracker:
        def list_providers(self):
            return [prov]

    doctor.check_providers(_Tracker())
    out = capsys.readouterr().out
    assert "[WARN] provider: nonascii-key-prov:" in out
    assert "non-ASCII character" in out
    assert doctor.API_KEY_HINT in out
    assert "[OK]" not in out
    assert api_key not in out


def test_doctor_ignores_non_ascii_api_key_when_auth_type_none(capsys) -> None:
    """When auth_type is 'none', api_key is not sent in auth headers."""
    class _Prov:
        name = "no-auth-nonascii"
        models = {"m": "m"}
        api_key = "sk-unused\u2013val"
        base_url = "https://example.invalid/v1"
        endpoint_path = "/chat/completions"
        headers_template = {}
        auth_type = "none"
        auth_header_name = None

    class _Tracker:
        def list_providers(self):
            return [_Prov()]

    doctor.check_providers(_Tracker())
    out = capsys.readouterr().out
    assert "non-ASCII" not in out
    assert doctor.API_KEY_HINT not in out


@pytest.mark.parametrize("api_key", [
    "Bearer sk-sentinel-123",
    "bearer sk-sentinel-456",
    "BEARER sk-sentinel-789",
])
def test_doctor_warns_on_redundant_bearer_prefix_without_leaking(capsys, api_key) -> None:
    """Q25/Q27: endpoint/providers.py prepends 'Bearer ' for auth_type='bearer'."""
    class _Prov:
        name = "double-bearer-prov"
        models = {"m": "m"}
        base_url = "https://example.invalid/v1"
        endpoint_path = "/chat/completions"
        headers_template = {}
        auth_type = "bearer"
        auth_header_name = None

    prov = _Prov()
    prov.api_key = api_key

    class _Tracker:
        def list_providers(self):
            return [prov]

    doctor.check_providers(_Tracker())
    out = capsys.readouterr().out
    assert "[WARN] provider: double-bearer-prov:" in out
    assert "redundant 'Bearer ' prefix" in out
    assert doctor.API_KEY_HINT in out
    assert "[OK]" not in out
    assert api_key not in out


@pytest.mark.parametrize("auth_type", ["header", "none"])
def test_doctor_ignores_bearer_prefix_when_auth_type_not_bearer(capsys, auth_type) -> None:
    """Only auth_type='bearer' prepends 'Bearer ' automatically."""
    class _Prov:
        name = f"non-bearer-{auth_type}"
        models = {"m": "m"}
        api_key = "Bearer sk-intentional-value"
        base_url = "https://example.invalid/v1"
        endpoint_path = "/chat/completions"
        headers_template = {}
        auth_header_name = "Authorization" if auth_type == "header" else None

    prov = _Prov()
    prov.auth_type = auth_type

    class _Tracker:
        def list_providers(self):
            return [prov]

    doctor.check_providers(_Tracker())
    out = capsys.readouterr().out
    assert "redundant 'Bearer ' prefix" not in out
    assert doctor.API_KEY_HINT not in out


@pytest.mark.parametrize(
    "auth_type,auth_header_name,hdrs,expected_key",
    [
        ("bearer", None, {"authorization": "Bearer stale-secret"}, "authorization"),
        ("bearer", None, {"Authorization": "Bearer stale-secret"}, "Authorization"),
        ("bearer", None, {"content-type": "text/plain"}, "content-type"),
        ("header", "X-API-Key", {"x-api-key": "stale-secret"}, "x-api-key"),
    ],
)
def test_doctor_warns_on_headers_template_managed_header_conflict(
    capsys, auth_type, auth_header_name, hdrs, expected_key
) -> None:
    """Catch case-insensitive conflicts with headers set by endpoint/providers.py."""
    class _Prov:
        name = "conflict-prov"
        models = {"m": "m"}
        api_key = "sk-valid-key"
        base_url = "https://example.invalid/v1"
        endpoint_path = "/chat/completions"
        headers_template = hdrs

    prov = _Prov()
    prov.auth_type = auth_type
    prov.auth_header_name = auth_header_name

    class _Tracker:
        def list_providers(self):
            return [prov]

    doctor.check_providers(_Tracker())
    out = capsys.readouterr().out
    assert "[WARN]" in out
    assert f"conflicts with managed header" in out
    assert expected_key in out
    assert doctor.HEADERS_ENTRY_HINT in out
    assert "[OK]" not in out
    assert "stale-secret" not in out


def test_doctor_allows_authorization_header_in_headers_template_when_auth_none(capsys) -> None:
    """When auth_type='none', endpoint/providers.py does not set Authorization."""
    class _Prov:
        name = "custom-auth-none"
        models = {"m": "m"}
        api_key = "sk-unused"
        base_url = "https://example.invalid/v1"
        endpoint_path = "/chat/completions"
        headers_template = {"Authorization": "Basic custom-secret"}
        auth_header_name = None

    prov = _Prov()
    prov.auth_type = "none"

    class _Tracker:
        def list_providers(self):
            return [prov]

    doctor.check_providers(_Tracker())
    out = capsys.readouterr().out
    assert "conflicts with managed header" not in out
    assert "[OK]" in out


@pytest.mark.parametrize(
    "hdrs,expected_a,expected_b",
    [
        ({"X-Trace": "secret-a", "x-trace": "secret-b"}, "X-Trace", "x-trace"),
        ({"x-opencode-session": "uuid-a", "X-OpenCode-Session": "uuid-b"}, "x-opencode-session", "X-OpenCode-Session"),
        ({"X-Custom": "1", "X-CUSTOM": "2"}, "X-Custom", "X-CUSTOM"),
    ],
)
def test_doctor_warns_on_duplicate_case_insensitive_headers_template_keys(
    capsys, hdrs, expected_a, expected_b
) -> None:
    """Catch duplicate headers_template keys differing only in case (httpx sends both)."""
    class _Prov:
        name = "dup-hdr-prov"
        models = {"m": "m"}
        api_key = "sk-valid-key"
        base_url = "https://example.invalid/v1"
        endpoint_path = "/chat/completions"
        headers_template = hdrs
        auth_type = "bearer"
        auth_header_name = None

    class _Tracker:
        def list_providers(self):
            return [_Prov()]

    doctor.check_providers(_Tracker())
    out = capsys.readouterr().out
    assert "[WARN]" in out
    assert "duplicate headers_template header" in out
    assert expected_a in out
    assert expected_b in out
    assert doctor.HEADERS_ENTRY_HINT in out
    assert "[OK]" not in out
    assert "secret-a" not in out
    assert "secret-b" not in out
    assert "uuid-a" not in out
    assert "uuid-b" not in out


def test_doctor_allows_distinct_headers_template_keys(capsys) -> None:
    """Distinct header names pass cleanly."""
    class _Prov:
        name = "distinct-hdr-prov"
        models = {"m": "m"}
        api_key = "sk-valid-key"
        base_url = "https://example.invalid/v1"
        endpoint_path = "/chat/completions"
        headers_template = {"X-Trace": "val-1", "X-Region": "eu"}
        auth_type = "bearer"
        auth_header_name = None

    class _Tracker:
        def list_providers(self):
            return [_Prov()]

    doctor.check_providers(_Tracker())
    out = capsys.readouterr().out
    assert "duplicate headers_template header" not in out
    assert "[OK]" in out


@pytest.mark.parametrize(
    "hdrs,expected_name",
    [
        ({"X-Trace": " secret-lead"}, "X-Trace"),
        ({"X-Trace": "secret-trail "}, "X-Trace"),
        ({"x-opencode-session": " uuid-both "}, "x-opencode-session"),
        ({"X-Custom": b" secret-bytes"}, "X-Custom"),
    ],
)
def test_doctor_warns_on_headers_template_value_whitespace(
    capsys, hdrs, expected_name
) -> None:
    """Catch leading/trailing whitespace in headers_template values (h11 LocalProtocolError)."""
    class _Prov:
        name = "ws-hdr-prov"
        models = {"m": "m"}
        api_key = "sk-valid-key"
        base_url = "https://example.invalid/v1"
        endpoint_path = "/chat/completions"
        headers_template = hdrs
        auth_type = "bearer"
        auth_header_name = None

    class _Tracker:
        def list_providers(self):
            return [_Prov()]

    doctor.check_providers(_Tracker())
    out = capsys.readouterr().out
    assert "[WARN]" in out
    assert "leading/trailing whitespace in header value" in out
    assert expected_name in out
    assert doctor.HEADERS_ENTRY_HINT in out
    assert "[OK]" not in out
    assert "secret-lead" not in out
    assert "secret-trail" not in out
    assert "uuid-both" not in out
    assert "secret-bytes" not in out


def test_doctor_allows_headers_template_trimmed_value(capsys) -> None:
    """Trimmed header values with internal spaces pass cleanly."""
    class _Prov:
        name = "ok-hdr-prov"
        models = {"m": "m"}
        api_key = "sk-valid-key"
        base_url = "https://example.invalid/v1"
        endpoint_path = "/chat/completions"
        headers_template = {"X-Trace": "val-1", "User-Agent": "cognithor/1.0 demo"}
        auth_type = "bearer"
        auth_header_name = None

    class _Tracker:
        def list_providers(self):
            return [_Prov()]

    doctor.check_providers(_Tracker())
    out = capsys.readouterr().out
    assert "leading/trailing whitespace in header value" not in out
    assert "[OK]" in out


@pytest.mark.parametrize(
    "bad_header_name",
    [123, ["X-API-Key"], True, {"name": "X-API-Key"}],
)
def test_doctor_does_not_crash_on_non_string_auth_header_name_with_headers_template(
    capsys, bad_header_name
) -> None:
    """Q25/Q27: non-string auth_header_name must warn via _provider_auth_problem, not crash."""
    class _BadProv:
        name = "bad-auth-hdr"
        models = {"m": "m"}
        api_key = "sk-valid-key"
        base_url = "https://example.invalid/v1"
        endpoint_path = "/chat/completions"
        headers_template = {"X-Trace": "val-1"}
        auth_type = "header"
        auth_header_name = bad_header_name

    class _GoodProv:
        name = "later-ok-prov"
        models = {"m": "m"}
        api_key = "sk-valid-key"
        base_url = "https://example.invalid/v1"
        endpoint_path = "/chat/completions"
        headers_template = {"X-Trace": "val-2"}
        auth_type = "bearer"
        auth_header_name = None

    class _Tracker:
        def list_providers(self):
            return [_BadProv(), _GoodProv()]

    doctor.check_providers(_Tracker())
    out = capsys.readouterr().out
    assert "[WARN] provider: bad-auth-hdr:" in out
    assert "invalid auth_header_name" in out
    assert "[OK] provider: later-ok-prov:" in out
    assert "sk-valid-key" not in out


def test_doctor_header_auth_default_managed_conflict_still_warns(capsys) -> None:
    """Q25/Q27: None/empty auth_header_name still guards default managed header x-api-key."""
    class _Prov:
        name = "hdr-default-conflict"
        models = {"m": "m"}
        api_key = "sk-valid-key"
        base_url = "https://example.invalid/v1"
        endpoint_path = "/chat/completions"
        headers_template = {"X-Api-Key": "dup"}
        auth_type = "header"
        auth_header_name = None

    class _Tracker:
        def list_providers(self):
            return [_Prov()]

    doctor.check_providers(_Tracker())
    out = capsys.readouterr().out
    assert "[WARN]" in out
    assert "conflicts with managed header" in out
    assert "sk-valid-key" not in out


@pytest.mark.parametrize(
    "bad_endpoint_path",
    [123, ["/chat/completions"], True, {"path": "/chat/completions"}],
)
def test_doctor_does_not_crash_on_non_string_endpoint_path(
    capsys, bad_endpoint_path
) -> None:
    """Q25/Q27: non-string endpoint_path must warn instead of raising AttributeError."""
    class _BadProv:
        name = "bad-ep-path"
        models = {"m": "m"}
        api_key = "sk-valid-key"
        base_url = "https://example.invalid/v1"
        endpoint_path = bad_endpoint_path
        headers_template = {}
        auth_type = "bearer"
        auth_header_name = None

    class _GoodProv:
        name = "later-ok-prov"
        models = {"m": "m"}
        api_key = "sk-valid-key"
        base_url = "https://example.invalid/v1"
        endpoint_path = "/chat/completions"
        headers_template = {}
        auth_type = "bearer"
        auth_header_name = None

    class _Tracker:
        def list_providers(self):
            return [_BadProv(), _GoodProv()]

    doctor.check_providers(_Tracker())
    out = capsys.readouterr().out
    assert "[WARN] provider: bad-ep-path:" in out
    assert "invalid endpoint_path" in out
    assert f"got {type(bad_endpoint_path).__name__}" in out
    assert "[OK] provider: later-ok-prov:" in out
    assert "sk-valid-key" not in out


def test_doctor_valid_endpoint_path_still_passes(capsys) -> None:
    """Q25/Q27: valid string endpoint_path remains [OK]."""
    class _Prov:
        name = "good-ep-path"
        models = {"m": "m"}
        api_key = "sk-valid-key"
        base_url = "https://example.invalid/v1"
        endpoint_path = "/chat/completions"
        headers_template = {}
        auth_type = "bearer"
        auth_header_name = None

    class _Tracker:
        def list_providers(self):
            return [_Prov()]

    doctor.check_providers(_Tracker())
    out = capsys.readouterr().out
    assert "[OK] provider: good-ep-path:" in out
    assert "sk-valid-key" not in out


@pytest.mark.parametrize(
    "bad_base_url",
    [
        "http://[bad",
        "https://[::1",
        "http://example.com]80",
        "http://[:::1]:80/v1",
    ],
)
def test_doctor_does_not_crash_on_malformed_ipv6_base_url(
    capsys, bad_base_url
) -> None:
    """Q25/Q27: malformed IPv6 base_url must warn instead of raising ValueError."""
    class _BadProv:
        name = "bad-ipv6-url"
        models = {"m": "m"}
        api_key = "sk-valid-key"
        base_url = bad_base_url
        endpoint_path = "/chat/completions"
        headers_template = {}
        auth_type = "bearer"
        auth_header_name = None

    class _GoodProv:
        name = "later-ok-prov"
        models = {"m": "m"}
        api_key = "sk-valid-key"
        base_url = "https://example.invalid/v1"
        endpoint_path = "/chat/completions"
        headers_template = {}
        auth_type = "bearer"
        auth_header_name = None

    class _Tracker:
        def list_providers(self):
            return [_BadProv(), _GoodProv()]

    doctor.check_providers(_Tracker())
    out = capsys.readouterr().out
    assert "[WARN] provider: bad-ipv6-url:" in out
    assert "invalid base_url" in out
    assert "[OK] provider: later-ok-prov:" in out
    assert "sk-valid-key" not in out


def test_doctor_valid_ipv6_base_url_still_passes(capsys) -> None:
    """Q25/Q27: valid bracketed IPv6 base_url remains [OK]."""
    class _Prov:
        name = "good-ipv6-url"
        models = {"m": "m"}
        api_key = "sk-valid-key"
        base_url = "https://[2606:2800:220:1:248:1893:25c8:1946]/v1"
        endpoint_path = "/chat/completions"
        headers_template = {}
        auth_type = "bearer"
        auth_header_name = None

    class _Tracker:
        def list_providers(self):
            return [_Prov()]

    doctor.check_providers(_Tracker())
    out = capsys.readouterr().out
    assert "[OK] provider: good-ipv6-url:" in out
    assert "sk-valid-key" not in out


@pytest.mark.parametrize(
    "bad_base_url",
    [
        "https://example.invalid/v1\r\n/x",
        "https://example.invalid/v1\t/x",
        "https://example.invalid/v1\n",
    ],
)
def test_doctor_warns_on_control_chars_in_base_url(
    capsys, bad_base_url
) -> None:
    """Q25/Q27: CR/LF/control characters in base_url raise httpx.InvalidURL."""
    class _BadProv:
        name = "bad-ctrl-url"
        models = {"m": "m"}
        api_key = "sk-valid-key"
        base_url = bad_base_url
        endpoint_path = "/chat/completions"
        headers_template = {}
        auth_type = "bearer"
        auth_header_name = None

    class _Tracker:
        def list_providers(self):
            return [_BadProv()]

    doctor.check_providers(_Tracker())
    out = capsys.readouterr().out
    assert "[WARN] provider: bad-ctrl-url:" in out
    assert "invalid base_url" in out
    assert "sk-valid-key" not in out


@pytest.mark.parametrize(
    "bad_endpoint_path",
    [
        "/chat\r\n/completions",
        "/chat\n/completions",
        "/chat\t/completions",
        "/chat/completions\r\n",
    ],
)
def test_doctor_warns_on_control_chars_in_endpoint_path(
    capsys, bad_endpoint_path
) -> None:
    """Q25/Q27: CR/LF/control characters in endpoint_path raise httpx.InvalidURL."""
    class _BadProv:
        name = "bad-ctrl-path"
        models = {"m": "m"}
        api_key = "sk-valid-key"
        base_url = "https://example.invalid/v1"
        endpoint_path = bad_endpoint_path
        headers_template = {}
        auth_type = "bearer"
        auth_header_name = None

    class _Tracker:
        def list_providers(self):
            return [_BadProv()]

    doctor.check_providers(_Tracker())
    out = capsys.readouterr().out
    assert "[WARN] provider: bad-ctrl-path:" in out
    assert "control character" in out
    assert "sk-valid-key" not in out


@pytest.mark.parametrize(
    "bad_base_url",
    [
        " https://example.invalid/v1",
        "https://example.invalid/v1 ",
        "https://example.invalid/v 1",
    ],
)
def test_doctor_warns_on_whitespace_in_base_url(capsys, bad_base_url) -> None:
    """Q25/Q27: endpoint/providers.py passes base_url unstripped to httpx.Client."""
    class _BadProv:
        name = "bad-ws-url"
        models = {"m": "m"}
        api_key = "sk-valid-key"
        base_url = bad_base_url
        endpoint_path = "/chat/completions"
        headers_template = {}
        auth_type = "bearer"
        auth_header_name = None

    class _Tracker:
        def list_providers(self):
            return [_BadProv()]

    doctor.check_providers(_Tracker())
    out = capsys.readouterr().out
    assert "[WARN] provider: bad-ws-url:" in out
    assert "invalid base_url" in out
    assert "sk-valid-key" not in out


@pytest.mark.parametrize(
    "bad_endpoint_path",
    [
        " /chat/completions",
        "/chat/completions ",
        "/chat /completions",
    ],
)
def test_doctor_warns_on_whitespace_in_endpoint_path(
    capsys, bad_endpoint_path
) -> None:
    """Q25/Q27: whitespace in endpoint_path is percent-encoded to %20 by httpx."""
    class _BadProv:
        name = "bad-ws-path"
        models = {"m": "m"}
        api_key = "sk-valid-key"
        base_url = "https://example.invalid/v1"
        endpoint_path = bad_endpoint_path
        headers_template = {}
        auth_type = "bearer"
        auth_header_name = None

    class _Tracker:
        def list_providers(self):
            return [_BadProv()]

    doctor.check_providers(_Tracker())
    out = capsys.readouterr().out
    assert "[WARN] provider: bad-ws-path:" in out
    assert "whitespace" in out
    assert "sk-valid-key" not in out


@pytest.mark.parametrize(
    "bad_base_url",
    [
        "https://example.invalid/v1?api-version=2024",
        "https://example.invalid/v1?api_key=topsecret_qp_123",
        "https://example.invalid/v1?",
        "https://example.invalid/v1#topsecret_frag_456",
        "https://example.invalid/v1#",
    ],
)
def test_doctor_warns_on_query_or_fragment_in_base_url(
    capsys, bad_base_url
) -> None:
    """Q25/Q27: base_url query/fragment breaks base.rstrip('/') + endpoint_path and must not leak values."""
    class _BadProv:
        name = "bad-qf-url"
        models = {"m": "m"}
        api_key = "sk-valid-key"
        base_url = bad_base_url
        endpoint_path = "/chat/completions"
        headers_template = {}
        auth_type = "bearer"
        auth_header_name = None

    class _Tracker:
        def list_providers(self):
            return [_BadProv()]

    doctor.check_providers(_Tracker())
    out = capsys.readouterr().out
    assert "[WARN] provider: bad-qf-url:" in out
    assert "invalid base_url" in out
    assert "query or '#' fragment" in out
    assert "topsecret_qp_123" not in out
    assert "topsecret_frag_456" not in out
    assert "sk-valid-key" not in out


@pytest.mark.parametrize(
    "bad_endpoint_path",
    [
        "/chat/completions#frag",
        "/chat/completions#",
        "/chat\\completions",
        "\\v1\\chat",
    ],
)
def test_doctor_warns_on_fragment_or_backslash_in_endpoint_path(
    capsys, bad_endpoint_path
) -> None:
    """Q25/Q27: '#' fragments are stripped by httpx and '\\\\' is invalid in paths."""
    class _BadProv:
        name = "bad-ep-frag"
        models = {"m": "m"}
        api_key = "sk-valid-key"
        base_url = "https://example.invalid/v1"
        endpoint_path = bad_endpoint_path
        headers_template = {}
        auth_type = "bearer"
        auth_header_name = None

    class _Tracker:
        def list_providers(self):
            return [_BadProv()]

    doctor.check_providers(_Tracker())
    out = capsys.readouterr().out
    assert "[WARN] provider: bad-ep-frag:" in out
    assert "invalid endpoint_path" in out
    assert "sk-valid-key" not in out


def test_doctor_allows_query_in_endpoint_path(capsys) -> None:
    """Azure-style query params on endpoint_path stay [OK]."""
    class _OkProv:
        name = "ok-ep-query"
        models = {"m": "m"}
        api_key = "sk-valid-key"
        base_url = "https://example.invalid/v1"
        endpoint_path = "/chat/completions?api-version=2024-02-01"
        headers_template = {}
        auth_type = "bearer"
        auth_header_name = None

    class _Tracker:
        def list_providers(self):
            return [_OkProv()]

    doctor.check_providers(_Tracker())
    out = capsys.readouterr().out
    assert "[OK] provider: ok-ep-query:" in out
    assert "sk-valid-key" not in out


def test_doctor_warns_on_inactive_provider_or_disabled_model_for_agent(capsys) -> None:
    """check_agents() warns when an agent's provider is inactive or model is disabled."""
    class _Agent:
        def __init__(self, name, agent_id, model_ref):
            self.name = name
            self.agent_id = agent_id
            self.model_ref = model_ref
            self.context_window = 1_000_000
            self.max_past_actions = 128

    class _Prov:
        def __init__(self, name, is_active=True, active_models=None):
            self.name = name
            self.models = {"m1": "m1"}
            self.is_active = is_active
            self.active_models = active_models if active_models is not None else {"m1": True}

    class _AgentMgr:
        def list_agents(self):
            return [
                _Agent("a-inactive", "id1", "p-off::m1"),
                _Agent("a-disabled", "id2", "p-dis::m1"),
                _Agent("a-ok", "id3", "p-ok::m1"),
            ]

    class _AppMgr:
        def list_enabled_agent_apps(self, _agent_id):
            return ["read_from_file"]

    class _Tracker:
        def list_providers(self):
            return [
                _Prov("p-off", is_active=False, active_models={"m1": True}),
                _Prov("p-dis", is_active=True, active_models={"m1": False}),
                _Prov("p-ok", is_active=True, active_models={"m1": True}),
            ]

    doctor.check_agents(_AgentMgr(), _AppMgr(), tracker=_Tracker())
    out = capsys.readouterr().out
    assert "[WARN] agent: a-inactive (id1):" in out
    assert "provider 'p-off' is inactive" in out
    assert "[WARN] agent: a-disabled (id2):" in out
    assert "model 'm1' is disabled on 'p-dis'" in out
    assert "[OK] agent: a-ok (id3):" in out


@pytest.mark.parametrize("bad_url", [
    "https://api.example.invalid\\v1",
    "https://api.example.invalid/v1\\chat",
    "http://127.0.0.1:8080\\api",
])
def test_doctor_warns_on_backslash_in_base_url(capsys, bad_url) -> None:
    """Q25/Q27: backslash in base_url is rejected or misrouted by HTTP clients."""
    class _BadProv:
        name = "bs-base-url"
        models = {"m1": "m1"}
        api_key = "sk-valid-key"
        base_url = bad_url
        endpoint_path = "/chat/completions"
        headers_template = {}
        auth_type = "bearer"
        auth_header_name = None

    class _OkProv:
        name = "plain-base-url"
        models = {"m1": "m1"}
        api_key = "sk-valid-key"
        base_url = "https://api.example.invalid/v1"
        endpoint_path = "/chat/completions"
        headers_template = {}
        auth_type = "bearer"
        auth_header_name = None

    class _Tracker:
        def list_providers(self):
            return [_BadProv(), _OkProv()]

    doctor.check_providers(_Tracker())
    out = capsys.readouterr().out
    assert "[WARN] provider: bs-base-url:" in out
    assert "invalid base_url" in out
    assert "[OK] provider: plain-base-url:" in out
    assert "sk-valid-key" not in out


@pytest.mark.parametrize("bad_url", [
    "https://alice:topsecret123@api.example.invalid/v1",
    "https://tokenonly@api.example.invalid/v1",
    "https://svcacct:s3cr3tpw@127.0.0.1:4464/v1",
    "https://alice:topsecret123@",
    "https://alice:topsecret123@:8080/v1",
    "https://alice:topsecret123@[::1/v1",
])
def test_doctor_warns_on_userinfo_in_base_url_without_leaking(capsys, bad_url) -> None:
    """Q25/Q27: embedded userinfo in base_url bypasses redaction and must WARN."""
    class _BadProv:
        name = "userinfo-base-url"
        models = {"m1": "m1"}
        api_key = "sk-valid-key"
        base_url = bad_url
        endpoint_path = "/chat/completions"
        headers_template = {}
        auth_type = "bearer"
        auth_header_name = None

    class _OkProv:
        name = "plain-base-url"
        models = {"m1": "m1"}
        api_key = "sk-valid-key"
        base_url = "https://api.example.invalid/v1"
        endpoint_path = "/chat/completions"
        headers_template = {}
        auth_type = "bearer"
        auth_header_name = None

    class _Tracker:
        def list_providers(self):
            return [_BadProv(), _OkProv()]

    doctor.check_providers(_Tracker())
    out = capsys.readouterr().out
    assert "[WARN] provider: userinfo-base-url:" in out
    assert "embedded userinfo" in out
    assert "topsecret123" not in out
    assert "tokenonly" not in out
    assert "s3cr3tpw" not in out
    assert "[OK] provider: plain-base-url:" in out
    assert "sk-valid-key" not in out


@pytest.mark.parametrize("bad_path,expected_substr", [
    ("//evil.example.invalid/v1/chat", "protocol-relative '//'"),
    ("https://alice:topsecret123@api.example.invalid/v1/chat", "embedded userinfo"),
    ("HTTPS://tokonly@api.example.invalid/v1/chat", "embedded userinfo"),
])
def test_doctor_warns_on_protocol_relative_or_userinfo_endpoint_path(
    capsys, bad_path, expected_substr
) -> None:
    """Q25/Q27: protocol-relative '//' or embedded userinfo in endpoint_path must WARN without leaking."""
    class _BadProv:
        name = "bad-ep-prov"
        models = {"m1": "m1"}
        api_key = "sk-valid-key"
        base_url = "https://api.example.invalid/v1"
        endpoint_path = bad_path
        headers_template = {}
        auth_type = "bearer"
        auth_header_name = None

    class _OkProv:
        name = "plain-ep-prov"
        models = {"m1": "m1"}
        api_key = "sk-valid-key"
        base_url = "https://api.example.invalid/v1"
        endpoint_path = "/chat/completions"
        headers_template = {}
        auth_type = "bearer"
        auth_header_name = None

    class _Tracker:
        def list_providers(self):
            return [_BadProv(), _OkProv()]

    doctor.check_providers(_Tracker())
    out = capsys.readouterr().out
    assert "[WARN] provider: bad-ep-prov:" in out
    assert expected_substr in out
    assert "topsecret123" not in out
    assert "tokonly" not in out
    assert "[OK] provider: plain-ep-prov:" in out
    assert "sk-valid-key" not in out


@pytest.mark.parametrize("bad_path,expected_substr", [
    ("ftp://api.example.invalid/v1/chat", "unsupported URL scheme"),
    ("file:///etc/passwd", "unsupported URL scheme"),
    ("https://api.example.invalid:99999/v1/chat", "invalid port"),
    ("https://api.example.invalid:abc/v1/chat", "invalid port"),
])
def test_doctor_warns_on_non_http_scheme_or_bad_port_endpoint_path(
    capsys, bad_path, expected_substr
) -> None:
    """Q25/Q27: non-http(s) scheme or invalid port in endpoint_path must WARN without leaking."""
    class _BadProv:
        name = "bad-ep-scheme-prov"
        models = {"m1": "m1"}
        api_key = "sk-valid-key"
        base_url = "https://api.example.invalid/v1"
        endpoint_path = bad_path
        headers_template = {}
        auth_type = "bearer"
        auth_header_name = None

    class _OkProv:
        name = "plain-ep-prov"
        models = {"m1": "m1"}
        api_key = "sk-valid-key"
        base_url = "https://api.example.invalid/v1"
        endpoint_path = "/chat/completions"
        headers_template = {}
        auth_type = "bearer"
        auth_header_name = None

    class _Tracker:
        def list_providers(self):
            return [_BadProv(), _OkProv()]

    doctor.check_providers(_Tracker())
    out = capsys.readouterr().out
    assert "[WARN] provider: bad-ep-scheme-prov:" in out
    assert expected_substr in out
    assert "[OK] provider: plain-ep-prov:" in out
    assert "sk-valid-key" not in out


@pytest.mark.parametrize("bad_path", [
    "/../admin/secret",
    "/v1/../chat/completions",
    "../chat/completions",
    "https://api.example.invalid/v1/../admin",
])
def test_doctor_warns_on_dotdot_segment_in_endpoint_path(capsys, bad_path) -> None:
    """Q25/Q27: '..' path-traversal segment in endpoint_path warns; '..hidden' and query stay OK."""
    class _Prov:
        def __init__(self, name: str, ep: str):
            self.name = name
            self.models = {"m1": "m1"}
            self.api_key = "sk-valid-key"
            self.base_url = "https://api.example.invalid/v1"
            self.endpoint_path = ep
            self.headers_template = {}
            self.auth_type = "bearer"
            self.auth_header_name = None

    class _Tracker:
        def list_providers(self):
            return [
                _Prov("bad-dotdot", bad_path),
                _Prov("ok-hidden-name", "/chat/..hidden"),
                _Prov("ok-query-dotdot", "/chat/completions?note=a/../b"),
                _Prov("ok-plain", "/chat/completions"),
            ]

    doctor.check_providers(_Tracker())
    out = capsys.readouterr().out
    assert "[WARN] provider: bad-dotdot:" in out
    assert "path-traversal segment" in out
    assert "[OK] provider: ok-hidden-name:" in out
    assert "[OK] provider: ok-query-dotdot:" in out
    assert "[OK] provider: ok-plain:" in out
    assert "sk-valid-key" not in out


@pytest.mark.parametrize("bad_path", [
    "/v1/%2e%2e/admin",
    "/v1/%2E./admin",
    "/v1/.%2e/admin",
    "/v1/..%2fadmin",
    "https://api.example.invalid/v1/%2e%2e/admin",
])
def test_doctor_warns_on_percent_encoded_dotdot_in_endpoint_path(capsys, bad_path) -> None:
    """Q25/Q27: percent-encoded '..' path-traversal segments in endpoint_path warn; query stays OK."""
    class _Prov:
        def __init__(self, name: str, ep: str):
            self.name = name
            self.models = {"m1": "m1"}
            self.api_key = "sk-valid-key"
            self.base_url = "https://api.example.invalid/v1"
            self.endpoint_path = ep
            self.headers_template = {}
            self.auth_type = "bearer"
            self.auth_header_name = None

    class _Tracker:
        def list_providers(self):
            return [
                _Prov("bad-pct-dotdot", bad_path),
                _Prov("ok-query-pct", "/chat/completions?q=%2e%2e"),
                _Prov("ok-plain", "/chat/completions"),
            ]

    doctor.check_providers(_Tracker())
    out = capsys.readouterr().out
    assert "[WARN] provider: bad-pct-dotdot:" in out
    assert "path-traversal segment" in out
    assert "[OK] provider: ok-query-pct:" in out
    assert "[OK] provider: ok-plain:" in out
    assert "sk-valid-key" not in out


@pytest.mark.parametrize("bad_url", [
    "https://api.example.invalid/v1/../admin",
    "https://api.example.invalid/v1/%2e%2e/admin",
    "https://api.example.invalid/v1/%2E./admin",
    "https://api.example.invalid/v1/.%2e/admin",
    "https://api.example.invalid/v1/..%2fadmin",
])
def test_doctor_warns_on_dotdot_in_base_url(capsys, bad_url) -> None:
    """Q25/Q27: literal or percent-encoded '..' path-traversal segments in base_url warn."""
    class _Prov:
        def __init__(self, name: str, url: str):
            self.name = name
            self.models = {"m1": "m1"}
            self.api_key = "sk-valid-key"
            self.base_url = url
            self.endpoint_path = "/chat/completions"
            self.headers_template = {}
            self.auth_type = "bearer"
            self.auth_header_name = None

    class _Tracker:
        def list_providers(self):
            return [
                _Prov("bad-base-dotdot", bad_url),
                _Prov("ok-hidden", "https://api.example.invalid/v1/..hidden"),
                _Prov("ok-plain", "https://api.example.invalid/v1"),
            ]

    doctor.check_providers(_Tracker())
    out = capsys.readouterr().out
    assert "[WARN] provider: bad-base-dotdot:" in out
    assert "path-traversal segment" in out
    assert "[OK] provider: ok-hidden:" in out
    assert "[OK] provider: ok-plain:" in out
    assert "sk-valid-key" not in out












