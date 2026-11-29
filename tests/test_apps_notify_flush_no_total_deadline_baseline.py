"""notify's flush does not thread its shared deadline into the DNS helpers (#283).

Issue #283 filed that a single ``execute`` can block for ``max_flush × timeout``
(~600 s at 20 × 30 s) because the per-request timeout is applied afresh to each
queued message, with a DNS resolution in ``_pinned_ip_for`` and another in
``_validate_url`` on every iteration.  Fix #208 later landed *part* of that:
``_flush`` (``apps/notify/handler.py:353-399``) now computes one
``deadline = time.monotonic() + timeout`` and gives ``opener.open`` only the
remaining budget.  But each message still calls ``_pinned_ip_for(u, …, timeout)``
and ``_validate_url(final_url, …, timeout)`` with the **full** configured
timeout, so the DNS half of the multiplication is not bounded by the shared
budget, and the flush result has no observable ``timed_out`` / ``skipped`` field.

COORDINATION.md:23 forbids builder edits to app handlers, so this file only
*observes* the shipped code: a structural read of ``_flush`` plus a real call to
it with recording stubs (no sockets, no real DNS).  Pinned as a KNOWN BASELINE
so threading the remaining budget into the DNS helpers and surfacing a timeout
result flips these; controls keep #208's shared socket deadline and the config
clamps anchored.
"""

from __future__ import annotations

import datetime
import inspect

from apps.notify import handler

AGENT = "notify-deadline-probe"
WEBHOOK = "https://hooks.legitimate-example.invalid/notify"
PINNED_IP = "93.184.216.34"
NOW = datetime.datetime(2026, 11, 29, 16, 25, 55)
TIMEOUT = 5
N_MESSAGES = 3


class _Store:
    """Minimal app_store stand-in with pending outbox rows — no DB."""

    def __init__(self, n: int) -> None:
        self.rows = {
            f"id{i}": {
                "id": f"id{i}",
                "agent_id": AGENT,
                "title": f"t{i}",
                "message": f"m{i}",
                "status": "pending",
                "response": "",
                "created_at": f"2026-11-29T16:25:5{i}",
                "delivered_at": None,
            }
            for i in range(n)
        }

    def all(self):
        return [dict(row) for row in self.rows.values()]

    def put(self, key: str, row: dict) -> None:
        self.rows[key] = dict(row)


class _Resp:
    encoding = "utf-8"
    status = 200

    def geturl(self) -> str:
        return WEBHOOK

    def read(self, _n: int) -> bytes:
        return b'{"ok":true}'

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> bool:
        return False


class _Opener:
    """Records the socket timeout and triggers the captured DNS resolver."""

    def __init__(self, resolve, open_timeouts: list) -> None:
        self._resolve = resolve
        self._open_timeouts = open_timeouts

    def open(self, req, timeout=None):
        self._open_timeouts.append(timeout)
        self._resolve(req.full_url)  # invokes _pinned_ip_for with captured budget
        return _Resp()


def _run_flush(monkeypatch, timeout: int = TIMEOUT, n: int = N_MESSAGES):
    open_timeouts: list = []
    validate_timeouts: list = []
    pin_timeouts: list = []

    def fake_validate(url, allow_private, timeout_seconds=None):
        validate_timeouts.append(timeout_seconds)
        return url, None

    def fake_pin(url, allow_private, timeout_seconds=None):
        pin_timeouts.append(timeout_seconds)
        return PINNED_IP, None

    def fake_opener(resolve, *extra):
        return _Opener(resolve, open_timeouts)

    monkeypatch.setattr(handler, "_validate_url", fake_validate)
    monkeypatch.setattr(handler, "_pinned_ip_for", fake_pin)
    monkeypatch.setattr(handler, "_build_pinned_opener", fake_opener)

    result = handler._flush(
        _Store(n), AGENT, {"webhook_url": WEBHOOK, "api_key": ""},
        2000, 50, n, timeout, False, NOW,
    )
    return result, open_timeouts, validate_timeouts, pin_timeouts


def test_shared_deadline_exists_but_dns_helpers_get_full_timeout_known_baseline() -> None:
    """KNOWN BASELINE (#283): one deadline for open, full timeout for DNS."""
    src = inspect.getsource(handler._flush)
    assert "deadline = time.monotonic() + timeout" in src  # #208 partial fix
    assert "deadline - time.monotonic()" in src  # open uses remaining budget
    assert "_pinned_ip_for(u, allow_private, timeout)" in src  # NOT remaining
    assert "_validate_url(final_url, allow_private, timeout)" in src  # NOT remaining
    assert "timed_out" not in src
    assert "skipped" not in src


def test_socket_open_uses_remaining_shared_budget_control(monkeypatch) -> None:
    """Control (#283): #208's shared deadline still bounds each socket open."""
    _result, open_timeouts, _validate, _pin = _run_flush(monkeypatch)
    assert len(open_timeouts) == N_MESSAGES
    assert all(0 < t <= TIMEOUT for t in open_timeouts)
    assert open_timeouts == sorted(open_timeouts, reverse=True)


def test_dns_helpers_get_a_fresh_full_timeout_per_message_known_baseline(monkeypatch) -> None:
    """KNOWN BASELINE (#283): each message re-spends the full DNS budget."""
    _result, _open, validate_timeouts, pin_timeouts = _run_flush(monkeypatch)
    assert pin_timeouts == [TIMEOUT] * N_MESSAGES
    # one upfront validation + one per response path, each with full timeout
    assert validate_timeouts == [TIMEOUT] * (N_MESSAGES + 1)


def test_flush_result_has_no_timeout_observability_known_baseline(monkeypatch) -> None:
    """KNOWN BASELINE (#283): no timed_out/skipped fields in the flush result."""
    result, _open, _validate, _pin = _run_flush(monkeypatch)
    assert result["success"] is True
    assert result["action"] == "flush"
    assert result["delivered"] == N_MESSAGES
    assert result["failed"] == 0
    assert "timed_out" not in result
    assert "skipped" not in result


def test_config_clamps_still_bound_timeout_and_flush_count_control() -> None:
    """Control (#283): the reachable config extremes stay 1..30 and 1..20."""
    assert handler._clamp_int(9999, handler._DEFAULT_TIMEOUT, 1, handler._MAX_TIMEOUT) == 30
    assert handler._clamp_int(-5, handler._DEFAULT_TIMEOUT, 1, handler._MAX_TIMEOUT) == 1
    assert handler._clamp_int(9999, handler._DEFAULT_MAX_FLUSH, 1, handler._MAX_MAX_FLUSH) == 20
    assert handler._clamp_int(-5, handler._DEFAULT_MAX_FLUSH, 1, handler._MAX_MAX_FLUSH) == 1
