import json
from pathlib import Path

from core.past_action import PastActionsService, classify_past_action_error
from secure_db_service import SecureDbService


def test_classify_past_action_error_categories():
    # Unknown command (e.g. LLM running raw shell command instead of terminal app)
    err = classify_past_action_error(
        "assistant",
        json.dumps({"error": "Unknown command: python3 -m unittest -v", "type": "error"}),
    )
    assert err is not None
    assert err["category"] == "unknown_command"
    assert "python3 -m unittest -v" in err["error_message"]

    # Path access denied from app handler
    err2 = classify_past_action_error(
        "assistant",
        json.dumps({"success": False, "error": "Path access denied: '' resolves outside allowed roots"}),
        app_id="read_from_file",
    )
    assert err2 is not None
    assert err2["category"] == "path_access_denied"
    assert err2["app_id"] == "read_from_file"

    # Normal success is not logged
    assert classify_past_action_error(
        "assistant",
        json.dumps({"success": True, "path": "/tmp/a.py"}),
        app_id="read_from_file",
    ) is None

    # User role messages are never logged as harness errors
    assert classify_past_action_error(
        "user",
        json.dumps({"error": "Unknown command: foo", "type": "error"}),
    ) is None


def test_past_action_error_logger_persists_beyond_trim_and_writes_jsonl(tmp_path: Path):
    db_path = tmp_path / "test.db"
    jsonl_path = tmp_path / "past_action_errors.jsonl"
    svc = SecureDbService(db_path=db_path, use_encryption=False)
    pas = PastActionsService(svc, error_log_path=str(jsonl_path))

    pas.record_action(
        "agent_1",
        "assistant",
        json.dumps({"error": "Unknown command: python3 -m unittest -v", "type": "error"}),
    )
    pas.record_action(
        "agent_1",
        "assistant",
        json.dumps({"success": False, "error": "Unknown op: 'list_sent'"}),
        app_id="agent_mail",
    )
    # Fill past_actions and trim down to 1 row; error logs must remain intact.
    for i in range(5):
        pas.record_action("agent_1", "user", f"ok {i}")
    pas.trim_actions("agent_1", 1)
    assert pas.count_actions("agent_1") == 1

    logs = pas.get_error_logs(agent_id="agent_1")
    assert len(logs) == 2
    categories = {row["category"] for row in logs}
    assert categories == {"unknown_command", "unknown_op_or_id"}

    summary = pas.get_error_summary(agent_id="agent_1")
    assert summary["total"] == 2

    lines = jsonl_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 2
    parsed = [json.loads(line) for line in lines]
    assert {p["category"] for p in parsed} == {"unknown_command", "unknown_op_or_id"}
