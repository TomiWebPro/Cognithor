"""Shared ``AppRecordStore`` is re-initialised and fully decoded per load (#296).

``AppHandlerContext.app_store()`` builds a fresh ``AppRecordStore`` on every
handler execute, and the constructor re-runs the two DDL statements each time.
``AppRecordStore._rows()`` is a plain ``SELECT ... WHERE agent_id = ? AND app_id = ?``
with **no LIMIT**, and ``all()`` json-decodes every row in the bucket. The two
messaging apps deliberately use the ``__shared__`` bucket with only
per-recipient caps, so rows addressed to a never-polled recipient are never
pruned and every later read re-parses the whole history just to render a
capped tab preview. ``agent_mail`` loads the whole store once up front and a
second time inside ``done()`` on every single op.

Observation smokes: structural facts only (no LIMIT on the read, every full
body surviving ``all()``, one DDL pass per store construction, two full loads
per ``agent_mail`` op), never message wording, ids or timestamps. The waste is
pinned as a KNOWN BASELINE so a bounded-load / capped-store fix flips these
assertions.
"""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import pytest

from app_check import make_services, stop_services
from core.app.app_manager import AppHandlerContext, AppRecordStore
from log_service import DbLogHandler

SENTINEL = "APP-RECORD-SENTINEL-296"
BIG_BODY = SENTINEL + "-" + ("B" * 4000)
SHARED = "__shared__"
N_RECORDS = 40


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


def _seed(store: AppRecordStore, n: int = N_RECORDS) -> None:
    """Fill one bucket with large bodies addressed to distinct, never-polled ids."""
    for i in range(n):
        store.put(f"rec-{i}", {"recipient": f"ghost-{i}", "body": BIG_BODY})


def test_all_loads_every_full_row_with_no_limit(monkeypatch) -> None:
    """KNOWN BASELINE (#296): ``all()`` decodes the whole unbounded bucket.

    A fix that adds a LIMIT / uses a count-only accessor must either stop
    returning every full body or issue a bounded read, flipping this assertion.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            svc = services["agent_app_mgr"]._svc
            store = AppRecordStore(svc, SHARED, "agent_mail")
            _seed(store)

            sqls: list[str] = []
            original_query = svc.query

            def spy(sql, params=None):
                sqls.append(sql)
                return original_query(sql, params)

            monkeypatch.setattr(svc, "query", spy)

            rows = store.all()

            # Structural fact, not wording: the whole shared bucket was decoded.
            assert len(rows) == N_RECORDS
            assert all(r["body"] == BIG_BODY for r in rows)
            assert len(sqls) == 1
            assert "LIMIT" not in sqls[0].upper()
        finally:
            stop_services(services)


def test_each_app_store_call_re_runs_ddl(monkeypatch) -> None:
    """KNOWN BASELINE (#296): a fresh store re-runs DDL on every execute.

    A fix that caches/reuses the store (or skips DDL after first init) drops the
    count and flips this assertion.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            svc = services["agent_app_mgr"]._svc
            ctx = AppHandlerContext(agent_app_mgr=services["agent_app_mgr"])

            ddl: list[str] = []
            original_script = svc.execute_script

            def spy(sql):
                ddl.append(sql)
                return original_script(sql)

            monkeypatch.setattr(svc, "execute_script", spy)

            first = ctx.app_store(aid, "agent_mail")
            second = ctx.app_store(aid, "agent_mail")

            assert first is not None and second is not None
            assert first is not second
            assert len(ddl) == 2
            assert all("CREATE TABLE IF NOT EXISTS agent_app_records" in s for s in ddl)
        finally:
            stop_services(services)


def test_agent_mail_op_loads_the_whole_store_twice(monkeypatch) -> None:
    """KNOWN BASELINE (#296): one full load up front, a second inside ``done()``.

    A fix that threads the already-loaded rows into ``done`` halves the count
    and flips this assertion.
    """
    from apps.agent_mail.handler import execute_agent_mail

    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            ctx = AppHandlerContext(agent_app_mgr=services["agent_app_mgr"])

            loads: list[AppRecordStore] = []
            original_all = AppRecordStore.all

            def spy_all(self):
                loads.append(self)
                return original_all(self)

            monkeypatch.setattr(AppRecordStore, "all", spy_all)

            result = execute_agent_mail(
                ctx, aid,
                {"op": "send", "to": "ghost", "subject": "s", "body": "b"},
                {},
            )

            assert result["success"] is True
            # Structural fact: two full-store reads for a single successful op.
            assert len(loads) == 2
        finally:
            stop_services(services)
