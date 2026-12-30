"""SSRF guard for monitor URLs.

Only public http/https targets are allowed. Hostnames are resolved and
every resolved address must be a public IP; private, loopback,
link-local, multicast, reserved, and unspecified addresses are blocked,
as are localhost names. The checker re-validates every redirect hop with
this same guard.

Known limitation (documented, MVP): DNS is resolved at validation time
and again by the HTTP client, so a DNS-rebinding attacker could in
theory swap answers between the two lookups. Pinning the validated IP
is a later hardening step.
"""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable
from urllib.parse import urlparse

Resolver = Callable[[str], list[str]]


class UnsafeUrlError(ValueError):
    pass


def _default_resolver(hostname: str) -> list[str]:
    infos = socket.getaddrinfo(hostname, None, proto=socket.IPPROTO_TCP)
    return sorted({info[4][0] for info in infos})


def _is_public_ip(value: str) -> bool:
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return False
    return bool(
        ip.is_global
        and not ip.is_private
        and not ip.is_loopback
        and not ip.is_link_local
        and not ip.is_multicast
        and not ip.is_reserved
        and not ip.is_unspecified
    )


def validate_public_url(url: str, resolver: Resolver | None = None) -> str:
    """Return the URL if it is a safe public http/https target, else raise."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise UnsafeUrlError("Only http and https URLs are allowed.")
    hostname = parsed.hostname
    if not hostname:
        raise UnsafeUrlError("URL must include a host.")
    if parsed.username or parsed.password:
        raise UnsafeUrlError("URLs with embedded credentials are not allowed.")
    lowered = hostname.lower().rstrip(".")
    if lowered == "localhost" or lowered.endswith(".localhost"):
        raise UnsafeUrlError("Localhost targets are not allowed.")

    # Literal IP hosts are checked directly without DNS.
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        pass
    else:
        if not _is_public_ip(hostname):
            raise UnsafeUrlError("Target IP address is not public.")
        return url

    resolve = resolver or _default_resolver
    try:
        addresses = resolve(hostname)
    except OSError as exc:
        raise UnsafeUrlError("Target host could not be resolved.") from exc
    if not addresses:
        raise UnsafeUrlError("Target host could not be resolved.")
    if not all(_is_public_ip(address) for address in addresses):
        raise UnsafeUrlError("Target host resolves to a non-public address.")
    return url
