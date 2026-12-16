"""Strict HTTPS-Only SSRF Guard for optional Fleet/Calendar dispatch publish webhooks."""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse

_BLOCKED_HOSTS = frozenset(
    {
        "localhost",
        "metadata.google.internal",
        "metadata",
        "169.254.169.254",
        "100.100.100.200",
        "0.0.0.0",
        "::1",
    }
)


def _is_forbidden_ip(ip_str: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return True
    return (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def validate_dispatch_webhook_url(url: str, *, resolve_dns: bool = False) -> str:
    """Validate optional dispatch webhook URL against SSRF vectors (HTTPS only, public hosts only)."""
    cleaned = (url or "").strip()
    if not cleaned:
        return ""

    parsed = urlparse(cleaned)
    if parsed.scheme.lower() != "https":
        raise ValueError("Dispatch webhook URL must use https:// scheme.")
    if parsed.username or parsed.password:
        raise ValueError("Dispatch webhook URL must not embed userinfo credentials.")

    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise ValueError("Dispatch webhook URL is missing a valid hostname.")
    if host in _BLOCKED_HOSTS or host.endswith(".internal") or host.endswith(".local"):
        raise ValueError(f"Dispatch webhook host {host!r} is blocked by SSRF policy.")

    try:
        ipaddress.ip_address(host)
        if _is_forbidden_ip(host):
            raise ValueError(f"Dispatch webhook IP {host!r} is non-public and blocked by SSRF policy.")
    except ValueError as exc:
        if "blocked by SSRF" in str(exc):
            raise
        if resolve_dns:
            try:
                infos = socket.getaddrinfo(host, parsed.port or 443, type=socket.SOCK_STREAM)
            except OSError as dns_exc:
                raise ValueError(f"Dispatch webhook host {host!r} failed DNS resolution.") from dns_exc
            for info in infos:
                ip_addr = str(info[4][0])
                if _is_forbidden_ip(ip_addr):
                    raise ValueError(f"Dispatch webhook host {host!r} resolves to private/blocked IP {ip_addr}.")

    return cleaned
