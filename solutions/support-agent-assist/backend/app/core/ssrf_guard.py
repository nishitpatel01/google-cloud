"""SSRF-hardened HTTPS URL validator for optional CRM / Zendesk / Salesforce wrap-up webhooks."""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse

_BLOCKED_HOSTNAMES = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "metadata.google.internal",
        "metadata",
        "169.254.169.254",
    }
)


class SSRFViolationError(ValueError):
    """Raised when a webhook URL targets a prohibited scheme, private IP, or metadata endpoint."""


def _assert_public_ip(ip_str: str) -> None:
    ip = ipaddress.ip_address(ip_str)
    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        raise SSRFViolationError(f"Blocked non-public IP address for webhook target: {ip_str}")


def validate_webhook_url(url: str, *, resolve_dns: bool = False) -> str:
    """Validate that an external CRM webhook URL is strictly HTTPS and not private/metadata."""
    cleaned = (url or "").strip()
    if not cleaned:
        raise SSRFViolationError("Webhook URL cannot be empty.")

    parsed = urlparse(cleaned)
    if parsed.scheme.lower() != "https":
        raise SSRFViolationError(f"Webhook URL must use HTTPS (got {parsed.scheme!r}).")
    if parsed.username or parsed.password:
        raise SSRFViolationError("Webhook URL must not embed credentials.")

    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise SSRFViolationError("Webhook URL is missing a hostname.")
    if host in _BLOCKED_HOSTNAMES or host.endswith(".internal") or host.endswith(".local"):
        raise SSRFViolationError(f"Blocked internal/metadata webhook host: {host!r}")

    # Direct IP literal check
    try:
        _assert_public_ip(host)
    except ValueError as exc:
        if isinstance(exc, SSRFViolationError):
            raise

    if resolve_dns:
        try:
            infos = socket.getaddrinfo(host, parsed.port or 443, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise SSRFViolationError(f"Unable to resolve webhook hostname {host!r}: {exc}") from exc
        for info in infos:
            addr = info[4][0]
            _assert_public_ip(addr)

    return cleaned
