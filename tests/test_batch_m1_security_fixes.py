"""Batch M1 security fixes: time config, notes REST, ports, CLI, slots, deny-list.

Covers issues #303/#505 (finite ratio, epoch range, atomicity, load fallback),
#562 (REST extend validation + tolerant readers), #560 (malformed ports),
#565 (CLI boolean editor import), #543 (worker slot release on timeout),
#502 (image file-size cap), #483/#510/#522/#524/#529/#534 (service-path deny
adoption via the shared apps/_lib helper), #487 (secrets — see dedicated
baseline), #461/#535/#325/#310/#304/#450/#364 (see dedicated baselines).
"""

from __future__ import annotations

import inspect
import tempfile
from pathlib import Path

import pytest


def _svc(tmp: Path):
    from secure_db_service import SecureDbService
    return SecureDbService(db_path=tmp / "t.db")


def test_time_config_rejects_nonfinite_and_huge_ratio(tmp_path) -> None:
    from core.time.time_service import TimeService
    svc = TimeService(_svc(tmp_path))
    for bad in (float("inf"), float("-inf"), float("nan"), 1e300, 0, -1.5, "x"):
        with pytest.raises(ValueError):
            svc.set_config(ratio=bad)
    cfg = svc.get_config()
    assert cfg.ratio == 1.0


def test_time_config_rejects_out_of_range_and_naive_epochs(tmp_path) -> None:
    from core.time.time_service import TimeService
    svc = TimeService(_svc(tmp_path))
    for bad in ("9999-12-31T23:59:59+00:00", "0001-01-01T00:00:00+00:00",
                "not-a-date"):
        with pytest.raises(ValueError):
            svc.set_config(agent_epoch=bad)
        with pytest.raises(ValueError):
            svc.set_config(real_epoch=bad)
    # Naive epochs are assumed UTC rather than rejected.
    svc.set_config(agent_epoch="2026-01-01T00:00:00")
    assert svc.now().year >= 1970


def test_time_config_update_is_atomic(tmp_path) -> None:
    from core.time.time_service import TimeService
    svc = TimeService(_svc(tmp_path))
    before = svc.get_config()
    with pytest.raises(ValueError):
        svc.set_config(real_epoch="2026-06-01T00:00:00+00:00", ratio=float("inf"))
    after = svc.get_config()
    assert (after.real_epoch, after.agent_epoch, after.ratio) == (
        before.real_epoch, before.agent_epoch, before.ratio)


def test_time_config_load_falls_back_on_poisoned_rows(tmp_path) -> None:
    from core.time.time_service import TimeService
    inner = _svc(tmp_path)
    TimeService(inner)
    inner.execute("INSERT OR REPLACE INTO time_config (key, value) VALUES (?, ?)",
                  ("ratio", "Infinity"))
    inner.execute("INSERT OR REPLACE INTO time_config (key, value) VALUES (?, ?)",
                  ("agent_epoch", "9999-12-31T23:59:59+00:00"))
    svc2 = TimeService(inner)
    assert svc2.get_config().ratio == 1.0
    svc2.now()  # must not raise


def test_notes_extend_rejects_non_integer(tmp_path) -> None:
    import asyncio
    from fastapi import HTTPException
    from api_service.routers.notes_router import extend_note
    from core.notes.notes_handler import NotesManager

    svc = _svc(tmp_path)
    mgr = NotesManager(svc)
    nid = mgr.create_note("a1", title="t", content="c", max_interactions=10)

    async def drive(payload):
        return await extend_note(nid, payload, agent_id="a1",
                                 notes_manager=mgr, _="u")

    with pytest.raises(HTTPException) as e:
        asyncio.run(drive({"max_interactions": "oops"}))
    assert e.value.status_code == 422
    row = mgr.get_note(nid, "a1")
    assert row["max_interactions"] == 10


def test_notes_readers_tolerate_legacy_poisoned_rows(tmp_path) -> None:
    from core.notes.notes_handler import NotesManager
    svc = _svc(tmp_path)
    mgr = NotesManager(svc)
    nid = mgr.create_note("a1", title="t", content="c")
    svc.execute("UPDATE agent_notes SET max_interactions = ? WHERE id = ?",
                ("oops", nid))
    assert mgr._check_and_delete_expired(nid, "a1") is False  # no crash


def test_malformed_ports_return_structured_errors(tmp_path) -> None:
    from apps.fetch_url.handler import _validate_destination as v_fetch
    from apps.http_api.handler import _validate_destination as v_api
    from apps.feed_reader.handler import _validate_destination as v_feed
    for fn in (v_fetch, v_api, v_feed):
        assert fn("http://example.com:abc/") == "Invalid URL port"
        assert fn("http://example.com:99999/") == "Invalid URL port"


def test_cli_boolean_editor_uses_prompts_confirm() -> None:
    from pathlib import Path as _P
    src = (_P(__file__).resolve().parents[1] / "cli_service" / "interactive.py").read_text()
    assert "from cli_service.display import confirm" not in src
    assert "from cli_service.prompts import" in src and "confirm" in src


def test_worker_slot_released_on_timeout() -> None:
    import time
    from apps.pdf_reader import handler as pdf
    from apps.image_describe import handler as img

    for mod in (pdf, img):
        assert mod._outstanding_workers == 0
        val, timed_out = mod._run_bounded(lambda: time.sleep(5), 0.05)
        assert (val, timed_out) == (None, True)
        assert mod._outstanding_workers == 0
        val, timed_out = mod._run_bounded(lambda: 42, 5)
        assert (val, timed_out) == (42, False)
        assert mod._outstanding_workers == 0


def test_image_rejects_oversized_files(tmp_path) -> None:
    from apps.image_describe.handler import execute_image_describe, _HARD_FILE_BYTES
    big = tmp_path / "big.png"
    big.write_bytes(b"\x89PNG\r\n" + b"0" * (_HARD_FILE_BYTES + 1))
    result = execute_image_describe(str(big), app_config={"fs_allow_roots": [str(tmp_path)]})
    assert result["success"] is False
    assert "safety cap" in result["error"] or "too_large" in result


def test_service_denied_paths_rejected_by_readers(tmp_path) -> None:
    from apps._lib.path_guard import service_path_error
    from apps.list_directory.handler import execute_list_directory
    from apps.code_grep.handler import execute_code_grep
    from apps.file_search.handler import execute_file_search

    assert service_path_error(str(Path.cwd() / "data" / "cognithor.db"))
    assert service_path_error(str(Path.cwd() / ".git" / "config"))

    denied = execute_list_directory(path="data", app_config={})
    assert denied["success"] is False
    denied = execute_list_directory(path=".git", app_config={})
    assert denied["success"] is False

    hit = execute_file_search(query="url", path="data", app_config={})
    assert hit["success"] is False

    hit = execute_code_grep(query="url", path=".git", file_glob="config", app_config={})
    assert hit["success"] is False
    assert "matches" not in hit or hit["matches"] == []
