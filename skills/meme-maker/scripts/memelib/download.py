"""Safe HTTP(S) retrieval.

Every hop is checked: scheme, credentials in the URL, and the addresses the
host resolves to. The connection is made to the address that passed the check
(the hostname is used only for TLS and the Host header), which closes the DNS
rebinding window between check and connect. Redirects are followed by hand so
that each hop receives the same checks.
"""
from __future__ import annotations

import http.client
import ipaddress
import socket
import ssl
import time
from dataclasses import dataclass, field
from typing import Callable
from urllib.parse import urljoin, urlsplit


class FetchError(Exception):
    """Retrieval failed."""


class UnsafeURL(FetchError):
    """The URL or one of its redirect hops is refused by policy."""


class OfflineError(FetchError):
    """A network request was attempted while offline mode is on."""


_sleep = time.sleep  # replaced in tests
_getaddrinfo = socket.getaddrinfo  # replaced in tests


def is_public_ip(ip: ipaddress._BaseAddress) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast
                or ip.is_reserved or ip.is_unspecified or not ip.is_global)


@dataclass
class Policy:
    timeout: float = 15.0
    retries: int = 2
    max_redirects: int = 5
    max_bytes: int = 15 * 1024 * 1024
    allow_private: bool = False
    offline: bool = False
    user_agent: str = "meme-maker-skill/0.1 (local command-line tool)"
    ip_check: Callable | None = None  # overrides the default address check

    @classmethod
    def from_config(cls, cfg: dict) -> "Policy":
        net = cfg["network"]
        return cls(timeout=float(net["timeout_seconds"]), retries=int(net["retries"]),
                   max_redirects=int(net["max_redirects"]),
                   max_bytes=int(float(net["max_download_mb"]) * 1024 * 1024),
                   allow_private=bool(net["allow_private_addresses"]),
                   offline=bool(net["offline"]), user_agent=str(net["user_agent"]))

    def address_allowed(self, ip) -> bool:
        if self.ip_check is not None:
            return bool(self.ip_check(ip))
        return self.allow_private or is_public_ip(ip)


@dataclass
class FetchResult:
    url: str
    final_url: str
    status: int
    headers: dict
    body: bytes
    hops: list = field(default_factory=list)


def check_url(url: str, policy: Policy) -> tuple[str, str, int, str, str]:
    """Validate url and return (scheme, host, port, pinned_ip, path)."""
    parts = urlsplit(url)
    scheme = (parts.scheme or "").lower()
    if scheme not in {"http", "https"}:
        raise UnsafeURL(f"scheme {scheme or '(none)'!r} is refused; use http or https")
    if parts.username or parts.password:
        raise UnsafeURL("URLs carrying credentials are refused")
    host = parts.hostname
    if not host:
        raise UnsafeURL("URL has no host")
    try:
        port = parts.port or (443 if scheme == "https" else 80)
    except ValueError as exc:
        raise UnsafeURL(f"invalid port in URL: {exc}") from exc
    try:
        infos = _getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as exc:
        raise FetchError(f"cannot resolve {host}: {exc}") from exc
    addresses = []
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if not policy.address_allowed(ip):
            raise UnsafeURL(f"{host} resolves to {ip}, a private, loopback, link-local "
                            "or otherwise non-public address")
        addresses.append(str(ip))
    if not addresses:
        raise FetchError(f"{host} resolved to no addresses")
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    return scheme, host, port, addresses[0], path


class _PinnedHTTP(http.client.HTTPConnection):
    def __init__(self, host, port, pinned_ip, timeout):
        super().__init__(host, port, timeout=timeout)
        self._pinned_ip = pinned_ip

    def connect(self):
        self.sock = socket.create_connection((self._pinned_ip, self.port), self.timeout)


class _PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, host, port, pinned_ip, timeout):
        super().__init__(host, port, timeout=timeout, context=ssl.create_default_context())
        self._pinned_ip = pinned_ip

    def connect(self):
        raw = socket.create_connection((self._pinned_ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(raw, server_hostname=self.host)


def _request_once(url: str, policy: Policy, accept: str):
    scheme, host, port, ip, path = check_url(url, policy)
    cls = _PinnedHTTPS if scheme == "https" else _PinnedHTTP
    conn = cls(host, port, ip, policy.timeout)
    try:
        conn.request("GET", path, headers={
            "User-Agent": policy.user_agent, "Accept": accept,
            "Accept-Encoding": "identity", "Connection": "close"})
        resp = conn.getresponse()
        headers = {k.lower(): v for k, v in resp.getheaders()}
        if resp.status in {301, 302, 303, 307, 308}:
            return resp.status, headers, b""
        length = headers.get("content-length")
        if length and length.isdigit() and int(length) > policy.max_bytes:
            raise FetchError(f"response of {int(length)} bytes exceeds the "
                             f"{policy.max_bytes}-byte download limit")
        chunks, total = [], 0
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > policy.max_bytes:
                raise FetchError(f"response exceeds the {policy.max_bytes}-byte download limit")
            chunks.append(chunk)
        return resp.status, headers, b"".join(chunks)
    finally:
        conn.close()


def _retry_delay(headers: dict, attempt: int) -> float:
    value = headers.get("retry-after", "")
    if value.isdigit():
        return min(float(value), 10.0)
    return min(0.5 * (2 ** attempt), 4.0)


def fetch(url: str, policy: Policy, accept: str = "*/*") -> FetchResult:
    """GET url under policy. Raises FetchError (or a subclass) on any failure."""
    if policy.offline:
        raise OfflineError("offline mode is on; no network request was made")
    hops, current = [], url
    for _ in range(policy.max_redirects + 1):
        last_error = None
        for attempt in range(policy.retries + 1):
            try:
                status, headers, body = _request_once(current, policy, accept)
            except UnsafeURL:
                raise
            except FetchError:
                raise
            except (OSError, http.client.HTTPException) as exc:
                last_error = FetchError(f"{current}: {type(exc).__name__}: {exc}")
                if attempt < policy.retries:
                    _sleep(_retry_delay({}, attempt))
                continue
            if status in {429, 502, 503, 504} and attempt < policy.retries:
                last_error = FetchError(f"{current}: HTTP {status}")
                _sleep(_retry_delay(headers, attempt))
                continue
            last_error = None
            break
        if last_error is not None:
            raise last_error
        hops.append({"url": current, "status": status})
        if status in {301, 302, 303, 307, 308}:
            location = headers.get("location")
            if not location:
                raise FetchError(f"{current}: redirect without a Location header")
            current = urljoin(current, location)
            continue
        if status != 200:
            hint = " (rate limited)" if status == 429 else ""
            raise FetchError(f"{current}: HTTP {status}{hint}")
        return FetchResult(url=url, final_url=current, status=status, headers=headers,
                           body=body, hops=hops)
    raise FetchError(f"{url}: more than {policy.max_redirects} redirects")
