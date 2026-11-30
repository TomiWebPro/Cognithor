"""Final 2xx body reads are byte-capped but not wall-clock bounded (#472).

Every network app computes a per-call monotonic ``deadline`` (#208/#218/#471),
but the terminal ``resp.read(cap + 1)`` is one bulk read guarded only by
urllib's per-``recv`` idle timeout. Because that idle clock resets on every
byte, a 200 that trickles forever reaches neither the byte cap nor the
deadline: the execute call hangs on the agent/simulator thread with no result
and no ``_update_tabs`` failure a human could observe.

Observation smokes (agent.md rule 1: observe, don't assert wording): a structural
read of each of the five final-body read sites (one bulk read of the full cap,
no time check after it) plus a functional drive of ``execute_http_api`` with a
recording stub opener — no sockets — showing the whole cap requested in a
single ``read`` call. Pinned as a KNOWN BASELINE so chunked, deadline-checked
reads flip these. No app, core or shared-lib edits.
"""

from __future__ import annotations

import inspect

from apps.fetch_url.handler import execute_fetch_url
from apps.feed_reader.handler import execute_feed_reader
from apps.http_api import handler as http_api
from apps.http_api.handler import execute_http_api
from apps.notify.handler import _flush as notify_flush
from apps.web_search.handler import execute_web_search

# (function, exact one-shot final read line) for each affected app.
READ_SITES = (
    (execute_fetch_url, "body_bytes = resp.read(max_bytes + 1)"),
    (execute_http_api, "raw = resp.read(max_bytes + 1)"),
    (execute_feed_reader, "raw = resp.read(max_bytes + 1)"),
    (execute_web_search, "raw = resp.read(_MAX_BODY_BYTES + 1)"),
    (notify_flush, "raw = resp.read(max_body + 1)"),
)


class _Resp:
    encoding = "utf-8"
    status = 200

    def __init__(self, reads: list, payload: bytes) -> None:
        self.reads = reads
        self.payload = payload
        self.headers = {"Content-Type": "text/plain"}

    def getcode(self) -> int:
        return 200

    def geturl(self) -> str:
        return "https://public.example.invalid/resource"

    def read(self, n: int) -> bytes:
        self.reads.append(n)
        return self.payload[:n]

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> bool:
        return False


class _Opener:
    def __init__(self, resp: _Resp) -> None:
        self.resp = resp

    def open(self, req, timeout=None):
        return self.resp


def test_final_body_reads_are_one_bulk_cap_read_known_baseline() -> None:
    """KNOWN BASELINE (#472): the whole cap is requested in one read, no time guard."""
    for fn, fragment in READ_SITES:
        src = inspect.getsource(fn)
        lines = src.splitlines()
        read_lines = [ln.strip() for ln in lines if "resp.read(" in ln]
        assert read_lines == [fragment]
        at = next(i for i, ln in enumerate(lines) if ln.strip() == fragment)
        # No deadline/monotonic check in the lines consuming the final read.
        assert not any(
            "monotonic" in ln or "deadline" in ln
            for ln in lines[at + 1 : at + 7]
        )


def test_deadline_exists_in_each_execute_path_control() -> None:
    """Control (#472): the budget is computed; the gap is only the final read."""
    for fn, _fragment in READ_SITES:
        assert "deadline" in inspect.getsource(fn)


def test_http_api_requests_the_whole_cap_in_one_read_known_baseline(
    monkeypatch,
) -> None:
    """KNOWN BASELINE (#472): a stubbed 200 records a single read of cap+1."""
    reads: list = []
    payload = b"A" * 40
    resp = _Resp(reads, payload)
    monkeypatch.setattr(http_api, "_validate_destination", lambda *a, **k: None)
    monkeypatch.setattr(
        http_api, "_build_pinned_opener", lambda resolve, *extra: _Opener(resp)
    )

    result = http_api.execute_http_api(
        "https://public.example.invalid/base", max_bytes=64, timeout_seconds=1
    )

    assert reads == [65]  # one bulk read of max_bytes + 1, not chunked
    assert result["success"] is True
    assert result["body_bytes_read"] == len(payload)


def test_byte_cap_still_truncates_an_overlong_body_control(monkeypatch) -> None:
    """Control (#472): the byte cap — not time — is the only active bound."""
    reads: list = []
    resp = _Resp(reads, b"B" * 100)
    monkeypatch.setattr(http_api, "_validate_destination", lambda *a, **k: None)
    monkeypatch.setattr(
        http_api, "_build_pinned_opener", lambda resolve, *extra: _Opener(resp)
    )

    result = http_api.execute_http_api(
        "https://public.example.invalid/base", max_bytes=64, timeout_seconds=1
    )

    assert reads == [65]
    assert result["truncated"] is True
    assert result["body_bytes_read"] == 64
