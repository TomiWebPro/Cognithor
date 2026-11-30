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
