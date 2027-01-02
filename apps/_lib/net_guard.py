"""Shared destination-safety predicate for every network-facing app.

Issue #333: each network app carried its own copy of a six-flag blocklist
(``is_private / is_loopback / is_link_local / is_multicast / is_reserved /
is_unspecified``).  On current interpreters none of those flags covers
RFC 6598 shared address space (``100.64.0.0/10``), so Tailscale/CGNAT
destinations — including this host's own admin API — were accepted as public.

The single definition below replaces those copies.  A destination is
reachable only when it is a global unicast address; everything else
(loopback, private, link-local, shared/CGNAT, documentation, reserved,
unspecified, multicast, ...) is blocked.  Callers keep the actual request
pinned to the address validated here (issues #088/#174), so this predicate
is the only policy decision that has to stay correct.
"""
from __future__ import annotations

import ipaddress
import socket
import threading
from typing import Optional


def is_blocked_ip(ip: ipaddress._BaseAddress) -> bool:
    """Return True when *ip* is not a public unicast destination.

    ``is_global`` is the authoritative test: it is False for private,
    loopback, link-local, reserved, unspecified, documentation and RFC 6598
    shared (``100.64.0.0/10``) space on both IPv4 and IPv6, including
    IPv4-mapped IPv6 literals.  ``is_multicast`` is spelled out separately
    because multicast addresses are reported as global in some Python
    versions.
    """
    return not ip.is_global or ip.is_multicast


_DNS_TIMEOUT_CAP = 5.0
# Issue #265: a burst of timed-out lookups must not strand an unbounded number
# of daemon threads inside getaddrinfo. Saturation returns None (the existing
# resolve-failure path) instead of spawning another worker. One pool serves all
# network apps, as large as their five separate pools of eight were together.
_DNS_WORKER_SEMAPHORE = threading.Semaphore(40)


def getaddrinfo_bounded(hostname: str, port: int,
                        timeout_seconds: Optional[float] = None) -> Optional[list]:
    """Bound ``socket.getaddrinfo`` with a deadline (issue #190).

    getaddrinfo has no timeout argument and blocks synchronously, so a
    blackholing/attacker-controlled resolver would hang the agent (and the
    human simulator) turn well past the connection timeout. Run the lookup on
    a daemon worker and join with a cap; on expiry return None so each caller's
    existing error path renders an observable failure. An expired daemon thread
    is simply left to finish; it never keeps the process alive.
    """
    box: dict = {}

    def worker():
        try:
            try:
                box["infos"] = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
            except Exception as exc:
                box["error"] = exc
        finally:
            _DNS_WORKER_SEMAPHORE.release()

    if not _DNS_WORKER_SEMAPHORE.acquire(blocking=False):
        return None
    try:
        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
    except Exception:
        _DNS_WORKER_SEMAPHORE.release()
        return None
    budget = _DNS_TIMEOUT_CAP if timeout_seconds is None else min(
        float(timeout_seconds), _DNS_TIMEOUT_CAP
    )
    thread.join(timeout=max(0.0, budget))
    if thread.is_alive():
        return None
    return box.get("infos")


def resolve_public_ips(hostname: str, port: int, timeout_seconds: Optional[float] = None) -> tuple[list[str], str | None]:
    """Resolve once; all-or-nothing public-address check.

    Returns (addresses, None) on success or ([], error) when any resolved
    address is non-public/unparseable or resolution fails. Callers pin the
    actual connection to one of the returned addresses, so the address that
    was validated is the address that is connected to (no check/connect skew).
    """
    infos = getaddrinfo_bounded(hostname, port, timeout_seconds)
    if infos is None:
        return [], f"Could not resolve host: {hostname}"

    addrs: list[str] = []
    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        addrs.append(sockaddr[0])
    if not addrs:
        return [], f"Could not resolve host: {hostname}"

    for addr in addrs:
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            return [], f"Blocked destination host/IP (unparseable resolved address): {hostname}"
        if is_blocked_ip(ip):
            return [], f"Blocked destination host/IP (not public): {hostname}"
    return addrs, None
