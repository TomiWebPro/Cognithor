"""Failed write_to_file writes produce a past-action summary (#578).

Issue #578: four of five failure modes returned no action summary, so the
cross-turn ``__past_actions__`` carried no cause line. Every failure now
summarizes as ``Write failed: <error>`` (bounded), mirroring edit_file.
"""

from __future__ import annotations

from apps.write_to_file.handler import WriteFileHandler


def _summary(result: dict):
    return WriteFileHandler().get_action_summary({}, result)


def test_each_failure_mode_summarizes() -> None:
    """All failure shapes yield a non-empty bounded summary."""
    for error in (
        "content exceeds max_file_bytes",
        "Path outside workspace: /etc/passwd",
        "Is a directory: /tmp/x",
        "content must be a string",
    ):
        summary = _summary({"success": False, "error": error})
        assert summary and summary.startswith("Write failed: ")
        assert error in summary
        assert len(summary) <= 300


def test_service_denial_passthrough_unchanged() -> None:
    """The #231 denial keeps its own richer summary."""
    summary = _summary({"success": False, "error": "denied",
                        "past_action_summary": "write_to_file denied: db"})
    assert summary == "write_to_file denied: db"


def test_success_unchanged() -> None:
    """The success summary keeps its exact shape."""
    summary = _summary({"success": True, "bytes_written": 12, "path": "f.txt"})
    assert summary == "Wrote 12 bytes to f.txt"
