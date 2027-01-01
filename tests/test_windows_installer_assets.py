"""Static + helper guards for the Windows guided installer and CLI prompts."""

from __future__ import annotations

import builtins
from pathlib import Path

import pytest

from cli_service.interactive import _parse_token_count
from cli_service.prompts import choose_many

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("name", ["install.ps1", "setup_windows.ps1"])
def test_launchers_are_ascii_and_have_no_bom(name: str) -> None:
    # Windows PowerShell 5.1's `irm ... | iex` turns a UTF-8 BOM into a bogus
    # command token ("﻿#Requires"), so the network-facing launcher MUST be
    # plain ASCII without a BOM.
    raw = (ROOT / "scripts" / name).read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf"), f"{name} must not start with a UTF-8 BOM"
    text = raw.decode("ascii")
    assert "setup_windows_core.ps1" in text
    assert "TrimStart" in text  # strips the core script's BOM before iex


def test_core_script_exists_and_defines_banner() -> None:
    core = (ROOT / "scripts" / "setup_windows_core.ps1").read_bytes()
    text = core.decode("utf-8-sig")
    assert "function Write-Banner" in text
    assert "function Invoke-Setup" in text
    assert "setup_windows_core.ps1" in (ROOT / "scripts" / "install.ps1").read_text(encoding="ascii")


def test_installer_keeps_existing_data_and_backs_up_before_reset() -> None:
    text = (ROOT / "scripts" / "setup_windows_core.ps1").read_bytes().decode("utf-8-sig")
    assert "Existing Cognithor data found" in text
    assert "Keeping existing databases" in text
    assert "Type RESET (exact uppercase)" in text
    assert "pre-reset-" in text
    assert "COGNITHOR_SETUP_NONINTERACTIVE" in text


def test_windows_installer_defaults_to_encrypted_databases() -> None:
    reqs = (ROOT / "requirements-windows.txt").read_text(encoding="utf-8")
    assert "sqlcipher3==" in reqs
    core = (ROOT / "scripts" / "setup_windows_core.ps1").read_bytes().decode("utf-8-sig")
    assert "function Ensure-SqlCipherDriver" in core
    assert "sqlcipher3.dbapi2" in core
    assert "sqlcipher3==0.7.0" in core
    assert "SQLCipher encryption driver installed" in core
    assert "Encrypted databases created in data\\" in core
    # Interactive/server launch commands must not force plain-text.
    assert "cli_service.server --no-encrypt" not in core
    assert "cli_service.server -i --no-encrypt" not in core
    assert "onboarding reset --force --no-encrypt" not in core
    assert "onboarding init --no-encrypt" not in core
    # The CLI probe accepts both SQLCipher drivers.
    interactive_src = (ROOT / "cli_service" / "interactive.py").read_text(encoding="utf-8")
    assert "from sqlcipher3 import dbapi2" in interactive_src


def test_credential_file_deletion_needs_two_step_exact_confirmation() -> None:
    text = (ROOT / "scripts" / "setup_windows_core.ps1").read_bytes().decode("utf-8-sig")
    assert 'Keep the one-time password file? [Y/n]' in text
    assert 'Confirm, I want it deleted' in text
    assert 'No, I want it deleted' not in text
    # Enter/default must never delete: deletion only inside the explicit phrase branch.
    assert "Press Enter once you have saved the password" not in text


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("4096", 4096),
        ("128K", 128000),
        ("128k", 128000),
        ("1M", 1_000_000),
        ("1.5M", 1_500_000),
        ("1 m", 1_000_000),
        ("1,000,000", 1_000_000),
        ("200000 tokens", 200000),
    ],
)
def test_parse_token_count_shorthand(raw: str, expected: int) -> None:
    assert _parse_token_count(raw) == expected


@pytest.mark.parametrize("raw", ["", "abc", "-5", "0", "1G"])
def test_parse_token_count_rejects_invalid(raw: str) -> None:
    with pytest.raises(ValueError):
        _parse_token_count(raw)


def test_choose_many_accepts_comma_lists(monkeypatch) -> None:
    answers = iter(["1,3,5"])
    monkeypatch.setattr(builtins, "input", lambda *_a, **_k: next(answers))
    assert choose_many([f"a{i}" for i in range(5)]) == [0, 2, 4]


def test_choose_many_accepts_ranges(monkeypatch) -> None:
    answers = iter(["2-4"])
    monkeypatch.setattr(builtins, "input", lambda *_a, **_k: next(answers))
    assert choose_many([f"a{i}" for i in range(5)]) == [1, 2, 3]


def test_choose_many_accepts_all(monkeypatch) -> None:
    answers = iter(["all"])
    monkeypatch.setattr(builtins, "input", lambda *_a, **_k: next(answers))
    assert choose_many(["a", "b", "c", "d"]) == [0, 1, 2, 3]


def test_choose_many_retries_after_invalid_input(monkeypatch) -> None:
    answers = iter(["bogus", "9", "1,2"])
    monkeypatch.setattr(builtins, "input", lambda *_a, **_k: next(answers))
    assert choose_many(["a", "b", "c"]) == [0, 1]
