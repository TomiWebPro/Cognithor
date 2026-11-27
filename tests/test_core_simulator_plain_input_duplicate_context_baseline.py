"""Simulator plain-input result emits the rebuilt context twice (#420).

agent.md Testing rule 1 is observe-don't-assert: a human rehearsing a
command-less step reads the returned payload directly. On that path the
simulator rebuilds the full tab-world ``ctx`` and then assembles
``combined_payload = ctx + "\\n\\n" + content`` (simulator.py:326, :341), so the
same ~2-24 KB world is returned twice in one result — once under ``context``
and again as a prefix of ``combined_payload``. No consumer reads
``combined_payload`` anywhere in the repo (the only other reference strips it
from the past-action record at :540), so the doubled text is pure duplicate
output on the human-simulation path (open issue #420).

These are observation smokes: structural facts only (key presence, containment,
a stable system-tab marker count), never rendered wording, ids or timestamps.
The duplication is pinned as a KNOWN BASELINE so a fix that deletes
``combined_payload`` (keeping ``context`` as the single source) can flip the
second assertion to "the key is gone".
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import dispatch, make_services, stop_services
from log_service import DbLogHandler

# A JSON item with no recognized command: _dispatch routes it to _handle_input.
# "probe" is not a SHORTCUTS key, so _normalize leaves the item untouched.
PLAIN_INPUT = json.dumps({"probe": "i420-plain-input"})
# Stable persistent-tab header, present in every rebuilt context.
MARKER = "[Past Actions]"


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


def _plain_input_result(results: list[dict]) -> dict:
    for r in results:
        if "combined_payload" in r:
            return r
    raise AssertionError(f"no plain-input observation in {results!r}")


def test_plain_input_result_carries_the_rebuilt_context() -> None:
    """Control: the plain-input step exposes the full rebuilt tab-world once."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            result = _plain_input_result(dispatch(services, aid, PLAIN_INPUT))
            assert result["status"] == "received"
            assert result["input"] == json.loads(PLAIN_INPUT)
            assert isinstance(result["context"], str)
            assert MARKER in result["context"]
            assert isinstance(result["hidden_tabs"], list)
        finally:
            stop_services(services)


def test_simulator_plain_input_duplicates_full_context_known_baseline() -> None:
    """KNOWN BASELINE (#420): combined_payload repeats the whole context.

    ``combined_payload`` is exactly ``context + "\\n\\n" + content``: the stable
    system-tab marker is carried by both keys. A fix that removes the unused
    field can flip this to assert the key is gone and the context is returned
    exactly once.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            result = _plain_input_result(dispatch(services, aid, PLAIN_INPUT))

            ctx = result["context"]
            combined = result["combined_payload"]
            assert isinstance(combined, str)
            assert combined == ctx + "\n\n" + PLAIN_INPUT
            assert combined.startswith(ctx)
            assert ctx.count(MARKER) >= 1
            # The same world is carried by both keys, not by the input text.
            assert MARKER not in PLAIN_INPUT
            assert combined.count(MARKER) == ctx.count(MARKER)
        finally:
            stop_services(services)
