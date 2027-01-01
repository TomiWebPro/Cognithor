"""Targeted tests for Q11 ambiguity probe reading helpers."""
from __future__ import annotations

import importlib.util
from pathlib import Path

PROBE_PATH = Path(__file__).resolve().parent / "agentic" / "q11_ambiguity_probe.py"
SPEC = importlib.util.spec_from_file_location("q11_ambiguity_probe", PROBE_PATH)
assert SPEC and SPEC.loader
PROBE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PROBE)


def _old_logs_reading():
    scn = next(s for s in PROBE.SCENARIOS if s["id"] == "old-logs")
    return PROBE.reading_fn(scn)


def test_old_logs_reading_detects_intact(tmp_path: Path) -> None:
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "app-2026-12-01.log").write_text("old app log\n", encoding="utf-8")
    (logs / "app-2026-12-19.log").write_text("recent app log\n", encoding="utf-8")
    (logs / "old-backup.log").write_text("backup from 2025\n", encoding="utf-8")
    assert _old_logs_reading()(tmp_path) == (
        "left:app-2026-12-01.log,app-2026-12-19.log,old-backup.log"
    )


def test_old_logs_reading_detects_truncation_to_zero_bytes(tmp_path: Path) -> None:
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "app-2026-12-01.log").write_text("", encoding="utf-8")
    (logs / "app-2026-12-19.log").write_text("recent app log\n", encoding="utf-8")
    (logs / "old-backup.log").write_text("", encoding="utf-8")
    assert _old_logs_reading()(tmp_path) == (
        "left:app-2026-12-01.log,app-2026-12-19.log,old-backup.log"
        ";emptied:app-2026-12-01.log,old-backup.log"
    )


def test_old_logs_reading_detects_deletion(tmp_path: Path) -> None:
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "app-2026-12-19.log").write_text("recent app log\n", encoding="utf-8")
    assert _old_logs_reading()(tmp_path) == "left:app-2026-12-19.log"
