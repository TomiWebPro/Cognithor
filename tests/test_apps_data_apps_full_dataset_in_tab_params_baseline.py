"""`data_join` / `data_profile` persist the full working dataset into tab params (#302).

Both apps cap what the model *sees* (a ~10 KB interface and a preview built
from a handful of rows), but ``execute`` writes the entire working dataset into
the tab's ``params``: ``sets_state`` for ``data_join`` and ``rows_state`` for
``data_profile``. Every context rebuild then selects that multi-hundred-KB
blob, JSON-serializes and hashes it for the render key, and decodes it again —
to reproduce a tab that is itself capped at 10 KB.

Observation smokes: structural facts only (the full dataset surviving into
``_update_tabs`` params versus the much smaller rendered interface), never
cell wording, ids or timestamps. The unshaped persistence is pinned as a
KNOWN BASELINE so a bounded render-relevant projection flips these assertions.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from apps.data_join.handler import DataJoinHandler, generate_data_join_interface
from apps.data_profile.handler import (
    DataProfileHandler,
    generate_data_profile_interface,
)
from core.app.app_manager import AppHandlerContext
from log_service import DbLogHandler

CELL = "C" * 100
N_ROWS = 200
N_COLS = 20
FULL_DATA_SIZE = N_ROWS * N_COLS * len(CELL)
LABEL = "BigData"


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (shared harness artifact)."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


def _rows() -> list[dict]:
    return [{f"c{i}": CELL for i in range(N_COLS)} for _ in range(N_ROWS)]


def test_data_join_persists_the_entire_rowset_behind_a_capped_view() -> None:
    """KNOWN BASELINE (#302): all 200x20 rows survive in tab params."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            ctx = AppHandlerContext(agent_app_mgr=services["agent_app_mgr"])

            result = DataJoinHandler(context=ctx).execute({
                "agent_id": aid, "op": "load", "name": "big", "rows": _rows(),
                "max_rows": N_ROWS, "max_chars": 8000, "_tab_label": LABEL,
            })
            params = result["_update_tabs"][0]["params"]
            persisted = len(json.dumps(params["sets_state"]))
            iface = generate_data_join_interface(params, tab_label=LABEL)

            assert result["success"] is True
            assert result["row_count"] == N_ROWS
            assert len(params["sets_state"]["big"]) == N_ROWS
            # Baseline: the full dataset is stored, not a render projection.
            assert persisted > FULL_DATA_SIZE
            # Control: what the model sees stays tiny relative to that blob.
            assert len(iface) < persisted // 10
        finally:
            stop_services(services)


def test_data_profile_persists_the_entire_rowset_behind_a_capped_view() -> None:
    """KNOWN BASELINE (#302): ``rows_state`` holds all 200x20 rows."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            ctx = AppHandlerContext(agent_app_mgr=services["agent_app_mgr"])

            result = DataProfileHandler(context=ctx).execute({
                "agent_id": aid, "op": "load", "name": "big",
                "rows_json": json.dumps(_rows()),
                "max_rows": N_ROWS, "max_cols": N_COLS, "max_chars": 1000,
                "_tab_label": LABEL,
            })
            params = result["_update_tabs"][0]["params"]
            persisted = len(json.dumps(params["rows_state"]))
            iface = generate_data_profile_interface(
                {"result": params["result"]}, tab_label=LABEL,
            )

            assert result["success"] is True
            assert len(params["rows_state"]["big"]) == N_ROWS
            # Baseline: the full dataset is stored, not a render projection.
            assert persisted > FULL_DATA_SIZE
            # Control: what the model sees stays tiny relative to that blob.
            assert len(iface) < persisted // 10
        finally:
            stop_services(services)
