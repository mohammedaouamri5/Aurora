"""Where a registered ``http`` skill is allowed to point.

An ``executor_url`` is a URL the agent service will POST to on demand and whose
response becomes a skill result. That is what makes a skill language-agnostic,
and it is also a server-side request forgery primitive: whoever can register a
skill chooses the destination, so an unvalidated URL lets them aim the agent
service at anything it can reach -- a cloud metadata endpoint, an internal admin
API -- and read the answer back as if it were tool output.

This module is the allowlist. It is applied in two places on purpose:

* when the URL is registered, so a bad target is rejected at the API boundary;
* again immediately before the request, because the check resolves DNS, and a
  name that resolved to a permitted address at registration time can resolve to
  a forbidden one later. Only the second check is authoritative.
"""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse

ALLOWED_SCHEMES = frozenset({"http", "https"})

# Networks that are never a legitimate skill executor, whatever the deployment
# looks like. The link-local range matters most: 169.254.169.254 is the cloud
# instance-metadata address on every major provider, and reaching it from a
# server that holds live credentials is the single highest-value SSRF target.
_ALWAYS_DENIED = (
    ipaddress.ip_network("169.254.0.0/16"),  # link-local, incl. cloud metadata
    ipaddress.ip_network("fe80::/10"),  # IPv6 link-local
    ipaddress.ip_network("100.64.0.0/10"),  # carrier-grade NAT
)

# Denied only in strict mode. Internal skills normally live on a private network
# -- that is the whole point of the http runtime type -- so blocking these by
# default would break the primary use case. Strict mode is for deployments where
# skill executors are expected on public addresses only.
_PRIVATE = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
)


class ExecutorUrlRejected(ValueError):
    """The URL is not an acceptable skill executor target."""


def _resolved_addresses(host: str) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    try:
        # A literal address needs no lookup; getaddrinfo handles both.
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise ExecutorUrlRejected(f"cannot resolve {host!r}: {exc}") from exc
    addresses = []
    for info in infos:
        try:
            addresses.append(ipaddress.ip_address(info[4][0]))
        except ValueError:
            continue
    if not addresses:
        raise ExecutorUrlRejected(f"{host!r} resolved to no usable address")
    return addresses


def _denied(address, strict: bool) -> str | None:
    for network in _ALWAYS_DENIED:
        if address in network:
            return f"{address} is link-local or cloud metadata"
    if strict:
        for network in _PRIVATE:
            if address in network:
                return f"{address} is a private or loopback address"
    return None


def check_executor_url(url: str, *, strict: bool = False) -> str:
    """Validate an executor URL and return it normalised.

    Raises :class:`ExecutorUrlRejected` with a reason. Every address a hostname
    resolves to must pass, not just the first: a name with both a public and a
    private record would otherwise be judged on whichever the resolver happened
    to return first.
    """
    if not url or not url.strip():
        raise ExecutorUrlRejected("executor_url is empty")

    parsed = urlparse(url.strip())
    if parsed.scheme.lower() not in ALLOWED_SCHEMES:
        raise ExecutorUrlRejected(
            f"scheme {parsed.scheme or '(none)'!r} is not allowed; "
            f"use one of {sorted(ALLOWED_SCHEMES)}"
        )
    if not parsed.hostname:
        raise ExecutorUrlRejected("executor_url has no host")
    if parsed.username or parsed.password:
        # Credentials in a URL are almost always a mistake, and they would end up
        # written to the registry row in plain text.
        raise ExecutorUrlRejected("executor_url must not embed credentials")

    host = parsed.hostname
    for address in _resolved_addresses(host):
        reason = _denied(address, strict)
        if reason:
            raise ExecutorUrlRejected(f"{host!r} is not an allowed target: {reason}")

    return url.strip()
