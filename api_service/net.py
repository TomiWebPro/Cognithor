"""Which address another device should type to reach this backend."""

from __future__ import annotations

import ipaddress
import socket

_ANY = {"", "0.0.0.0", "::"}


def _route_address() -> str | None:
    # Connecting a UDP socket sends nothing; it only picks the outgoing interface.
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(0.1)
            sock.connect(("10.254.254.254", 1))
            return sock.getsockname()[0]
    except OSError:
        return None


def lan_addresses() -> list[str]:
    """Private IPv4 addresses of this computer, the default route's first."""
    found = [_route_address()]
    try:
        found += [info[4][0] for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)]
    except OSError:
        pass
    result: list[str] = []
    for address in found:
        if not address or address in result:
            continue
        ip = ipaddress.ip_address(address)
        if ip.is_private and not ip.is_loopback and not ip.is_link_local:
            result.append(address)
    return result


def reachable_hosts(bind_host: str) -> list[str]:
    """Hosts to hand to a frontend for a server bound to ``bind_host``.

    A wildcard bind address is not a destination, so it is replaced by the
    LAN addresses. Without a network, only this computer can connect.
    """
    if bind_host.strip().strip("[]") not in _ANY:
        return [bind_host]
    return lan_addresses() or ["localhost"]


def connect_hints(bind_host: str, port: int) -> list[tuple[str, str]]:
    """Rows for the startup panel."""
    hosts = reachable_hosts(bind_host)
    if hosts[0] in ("localhost", "127.0.0.1", "::1"):
        return [
            ("This computer", f"http://localhost:{port}"),
            ("Other devices", "not reachable (set api_host to 0.0.0.0, and check the network)"),
        ]
    rows = [("This computer", f"http://localhost:{port}")] if bind_host in _ANY else []
    return rows + [("Other devices", f"http://{host}:{port}") for host in hosts]
