"""Q28: the H bundle writer scrubs credentials by construction.

Known credential values (provider key files, bootstrap passwords) and generic
auth-header / sk- token shapes must never reach a runs/ bundle or a raw file.
"""

from __future__ import annotations

import sys
from pathlib import Path

AG = Path(__file__).resolve().parents[1] / "tests" / "agentic"
sys.path.insert(0, str(AG))

import q_batch  # noqa: E402

FAKE_KEY = "sk-liveSECRET0123456789abcdefXYZ"
FAKE_PW = "admin-password-very-secret-123"
BEARER_TOKEN = "opaque-bearer-token-0123456789abcdef"


def _meta() -> dict:
    return {
        "agent_id": "agent-1", "model_ref": "opencode-go::subq-savant-1.4-free",
        "task": "t", "arm": "a", "goal": f"goal with {FAKE_KEY} and {FAKE_PW}",
        "temperature": 0.0, "max_turns": 4, "timeout_seconds": 60,
        "max_past_actions": 128, "max_tokens": 1024,
        "branch": "research/harness-eval", "commit": "abc1234",
        "passed": False, "failure_class": "MODEL-STRATEGY", "coverage": "Q28",
        "system_prompt_file": None, "system_prompt_chars": 0,
        "system_prompt": f"prompt {FAKE_KEY}",
    }


def _isolate(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".config" / "cognithor").mkdir(parents=True)
    (home / ".config" / "cognithor" / "opencode-go-api-key").write_text(FAKE_KEY + "\n")
    (home / ".config" / "cognithor" / "bootstrap-admin-password").write_text(FAKE_PW + "\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("COGNITHOR_BOOTSTRAP_FILE", raising=False)
    monkeypatch.setenv("COGNITHOR_BOOTSTRAP_ADMIN_PASSWORD", FAKE_PW)
    monkeypatch.setattr(q_batch, "RUNS", tmp_path / "runs")


def test_redact_secrets_masks_literals_and_token_shapes(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    out = q_batch.redact_secrets(
        f"key={FAKE_KEY} pw={FAKE_PW} auth=Bearer {BEARER_TOKEN} sk-x")
    assert FAKE_KEY not in out and FAKE_PW not in out
    assert BEARER_TOKEN not in out
    assert out.count("<REDACTED>") >= 3


def test_write_bundle_redacts_credentials(tmp_path, monkeypatch):
    _isolate(tmp_path, monkeypatch)
    run = {
        "status": "completed", "turn_count": 1,
        "final_response": f"reply {FAKE_KEY}",
        "usage": {"input_tokens": 1}, "hints": {}, "stall_reason": None,
        "repeat_streak": 0, "target_repeat_streak": 5, "elapsed_seconds": 1.0,
        "error": None,
        "turns": [{"response": f"see {FAKE_KEY} / Bearer {BEARER_TOKEN}",
                   "command_results": [], "usage": {"input_tokens": 1}}],
    }
    bundle = q_batch.write_bundle(
        "run-test", _meta(), run,
        {"tabs": [FAKE_PW], "auth": f"Bearer {BEARER_TOKEN}"},
        {"model": FAKE_KEY}, [], f"context holds {FAKE_KEY}",
        {"past_actions": [], "notes": [{"content": FAKE_PW}]}, [])
    files = [p for p in bundle.rglob("*") if p.is_file()]
    assert files
    for path in files:
        text = path.read_text(encoding="utf-8")
        assert FAKE_KEY not in text, path
        assert FAKE_PW not in text, path
        assert BEARER_TOKEN not in text, path
    assert "<REDACTED>" in (bundle / "state" / "context.txt").read_text(encoding="utf-8")
    # a bundle with nothing secret is written unchanged
    clean = q_batch.redact_secrets("plain bundle text")
    assert clean == "plain bundle text"


def test_redact_secrets_masks_json_credential_fields_and_auth_headers(tmp_path, monkeypatch):
    """Q28: throwaway deployment secrets and explicit Authorization headers.

    secret_key / encryption_key values from a fresh install live in deployment
    JSON, not in ~/.config/cognithor/, so shape-based redaction is required.
    """
    _isolate(tmp_path, monkeypatch)
    deployment_secret = "a" * 64
    encryption_secret = "b" * 64
    payload = (
        '{"secret_key": "' + deployment_secret + '", '
        '"encryption_key": "' + encryption_secret + '", '
        '"api_key": "<REDACTED>", '
        '"headers": {"authorization": "bearer ' + BEARER_TOKEN + '"}}'
    )
    out = q_batch.redact_secrets(payload)
    assert deployment_secret not in out and encryption_secret not in out
    assert BEARER_TOKEN not in out
    assert out.count("<REDACTED>") >= 4
    # already-redacted values stay idempotent
    assert q_batch.redact_secrets(out) == out
