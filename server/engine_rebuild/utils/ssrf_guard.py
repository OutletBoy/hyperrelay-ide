"""ssrf_guard.py -- defensive URL validation for outbound HTTP tools.

Centralises the three security gates required before any tool-initiated HTTP
call leaves the Rebuild engine:

1. Scheme allowlist (HTTP-family only).
2. Hostname resolution followed by a private/reserved address check.
3. Return of the resolved IP so the caller can pin the socket and prevent
   post-validation DNS rebinding.

The module is intentionally decoupled from ``httpx`` and any tool class so
multiple outbound tools (``WebFetchTool``, future providers' web browsing
helpers, MCP web resources) can share a single validation implementation.
"""
from __future__ import annotations

import dataclasses
import ipaddress
import socket
from typing import Optional, Tuple
from urllib.parse import urlparse, urlunparse

__all__ = [
    "ALLOWED_SCHEMES",
    "SsrfRejection",
    "SsrfValidation",
    "build_pinned_request",
    "validate_outbound_url",
]


# Only these URI schemes may leave the engine via an outbound HTTP tool. The
# set is deliberately narrow: anything that is not a standard HTTP family
# request surface (file://, gopher://, dict://, ftp://, data:, custom scheme
# handlers) is refused. New schemes must be added here explicitly -- silent
# acceptance is not acceptable for a security-critical allowlist.
ALLOWED_SCHEMES: frozenset[str] = frozenset({"http", "https"})


# Bucket labels for the ``reason`` field on a rejection. Kept as string
# constants rather than an Enum so callers can compose them directly into
# log lines or ToolResult content without enum-value unwrapping.
_REASON_SCHEME = "scheme_not_allowlisted"
_REASON_EMPTY_HOST = "missing_host"
_REASON_DNS_FAILURE = "dns_resolution_failed"
_REASON_PRIVATE_IP = "private_or_reserved_address"


@dataclasses.dataclass(frozen=True)
class SsrfRejection:
    """Immutable record describing why an outbound URL was refused."""

    reason: str
    message: str


@dataclasses.dataclass(frozen=True)
class SsrfValidation:
    """Outcome of ``validate_outbound_url``.

    Exactly one of ``rejection`` or ``resolved_ip`` is populated per instance.
    ``ok()`` is the convenience predicate callers should prefer over direct
    field inspection.
    """

    rejection: Optional[SsrfRejection]
    resolved_ip: Optional[str]
    scheme: Optional[str]
    host: Optional[str]
    port: Optional[int]

    def ok(self) -> bool:
        """Return ``True`` when the URL passed every gate."""
        return self.rejection is None


def _host_is_disallowed_ip(resolved: str) -> bool:
    """Return ``True`` when ``resolved`` parses to a non-public address.

    Covers loopback, link-local (including the cloud metadata address
    169.254.169.254), the three IPv4 RFC1918 private ranges, IPv6 loopback
    ``::1``, and the IPv6 unique-local ``fc00::/7`` block. Also rejects
    multicast, unspecified (0.0.0.0, ::), and reserved addresses as a
    defence-in-depth measure against less common SSRF vectors.
    """
    try:
        address = ipaddress.ip_address(resolved)
    except ValueError:
        # If ipaddress cannot parse the string, we have no basis to assert the
        # address is public. Fail closed.
        return True

    if address.is_loopback:
        return True
    if address.is_link_local:
        return True
    if address.is_private:
        return True
    if address.is_multicast:
        return True
    if address.is_unspecified:
        return True
    if address.is_reserved:
        return True

    # Explicit IPv6 unique-local range (fc00::/7). ``is_private`` already
    # covers this on modern stdlib versions, but the guarantee is re-asserted
    # here so the check is visible and survives any stdlib behaviour drift.
    if isinstance(address, ipaddress.IPv6Address):
        unique_local = ipaddress.IPv6Network("fc00::/7")
        if address in unique_local:
            return True

    return False


def _resolve_host(host: str) -> Optional[str]:
    """Return the first IP literal for ``host`` or ``None`` on DNS failure.

    Accepts IP literals by round-tripping them through ``socket.gethostbyname``
    -- the stdlib resolver returns the literal back unchanged, so the call is
    safe for both hostnames and IP inputs.
    """
    try:
        return socket.gethostbyname(host)
    except (socket.gaierror, socket.herror, OSError):
        return None


def validate_outbound_url(url: str) -> SsrfValidation:
    """Run every SSRF gate against ``url`` and return the verdict.

    The returned ``SsrfValidation`` carries both the rejection detail (when
    the URL is refused) and the resolved IP (when it is accepted). Callers
    that issue the HTTP request should pass the resolved IP to the HTTP
    client so DNS is not re-queried between validation and request dispatch.
    """
    parsed = urlparse(url)
    scheme = (parsed.scheme or "").lower()

    if scheme not in ALLOWED_SCHEMES:
        return SsrfValidation(
            rejection=SsrfRejection(
                reason=_REASON_SCHEME,
                message=(
                    "The URL scheme is not permitted; only standard HTTP-family "
                    "schemes are accepted."
                ),
            ),
            resolved_ip=None,
            scheme=scheme or None,
            host=parsed.hostname,
            port=parsed.port,
        )

    host = parsed.hostname
    if not host:
        return SsrfValidation(
            rejection=SsrfRejection(
                reason=_REASON_EMPTY_HOST,
                message=(
                    "The URL does not include a hostname component and cannot "
                    "be dispatched."
                ),
            ),
            resolved_ip=None,
            scheme=scheme,
            host=None,
            port=parsed.port,
        )

    resolved = _resolve_host(host)
    if resolved is None:
        return SsrfValidation(
            rejection=SsrfRejection(
                reason=_REASON_DNS_FAILURE,
                message=(
                    f"The hostname '{host}' could not be resolved to an IP "
                    "address; the request will not be attempted."
                ),
            ),
            resolved_ip=None,
            scheme=scheme,
            host=host,
            port=parsed.port,
        )

    if _host_is_disallowed_ip(resolved):
        return SsrfValidation(
            rejection=SsrfRejection(
                reason=_REASON_PRIVATE_IP,
                message=(
                    "The requested host resolves to a private or reserved "
                    "address and cannot be reached for security reasons."
                ),
            ),
            resolved_ip=resolved,
            scheme=scheme,
            host=host,
            port=parsed.port,
        )

    return SsrfValidation(
        rejection=None,
        resolved_ip=resolved,
        scheme=scheme,
        host=host,
        port=parsed.port,
    )


def build_pinned_request(url: str, verdict: SsrfValidation) -> Tuple[str, str]:
    """Rewrite ``url`` so the HTTP client connects directly to the verified IP.

    Returns ``(ip_literal_url, original_host_header)``. The caller should issue
    the request to ``ip_literal_url`` and set ``Host: original_host_header`` on
    the outgoing request so the remote server still sees the hostname the
    caller asked for.

    This closes the DNS-rebinding window without relying on an httpx resolver
    extension point: once the URL is rewritten to an IP literal, the HTTP
    client has no hostname left to re-resolve between this call and the socket
    open. The approach works on every supported httpx version because it uses
    nothing beyond the documented request surface.

    When the verdict lacks a resolved IP or host (defensive guard; should not
    occur on an ``ok()`` verdict), the original URL is returned unchanged and
    the host header falls back to the parsed hostname or empty string. Under
    the current SSRF gate this branch is unreachable on a passing verdict;
    the fallback exists so a misuse on a rejection path does not explode.
    """
    if not verdict.resolved_ip or not verdict.host:
        parsed = urlparse(url)
        return url, parsed.hostname or ""

    parsed = urlparse(url)
    resolved_ip = verdict.resolved_ip

    # Bracket IPv6 literals so the netloc remains a valid authority.
    if ":" in resolved_ip and not resolved_ip.startswith("["):
        ip_literal = f"[{resolved_ip}]"
    else:
        ip_literal = resolved_ip

    netloc = f"{ip_literal}:{parsed.port}" if parsed.port else ip_literal
    rewritten = parsed._replace(netloc=netloc)
    return urlunparse(rewritten), verdict.host
