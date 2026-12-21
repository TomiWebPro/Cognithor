"""Plain-text init must not touch the keyring (Q25 F5).

The README quickstart runs ``init --no-encrypt`` on headless boxes; resolving
the at-rest key there only produced a scary "Failed to unlock the collection!"
line and a false "created and stored in system keyring" claim.
"""
from __future__ import annotations

import secure_db_service
from cli_service import onboarding


def test_plaintext_init_never_resolves_a_keyring_key(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("keyring was touched for a plain-text init")

    monkeypatch.setattr(secure_db_service, "get_or_create_key", boom)
    assert onboarding._resolve_init_key(False) is None


def test_encrypted_init_still_resolves_the_key(monkeypatch):
    monkeypatch.setattr(secure_db_service, "get_or_create_key", lambda: "k-from-env")
    assert onboarding._resolve_init_key(True) == "k-from-env"


def test_status_lines_are_accurate(capsys):
    onboarding._key_status_line(False, None)
    onboarding._key_status_line(True, "key")
    onboarding._key_status_line(True, None)
    out = capsys.readouterr().out
    assert "plain-text mode - no keyring key needed" in out
    assert "SecureDbService key ready" in out
    assert "no SecureDbService key" in out
    # the old verbose line claimed keyring storage even when there was none
    assert "system keyring" not in out
