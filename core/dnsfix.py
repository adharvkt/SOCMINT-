"""DNS fallback.

Some networks/ISPs fail to resolve t.me (and other hosts) through the normal
Windows DNS, while Chrome still opens them because Chrome uses "Secure DNS"
(DNS-over-HTTPS). This module does the same for Python: when a host cannot be
resolved, it asks Cloudflare / Google DNS-over-HTTPS for the IP address and
tells Python's socket layer to use it. TLS still checks the real hostname, so
the connection stays secure.
"""
from __future__ import annotations

import json
import logging
import socket
import threading
import urllib.request

log = logging.getLogger(__name__)
_overrides: dict[str, str] = {}
_lock = threading.Lock()
_orig_getaddrinfo = socket.getaddrinfo

DOH_ENDPOINTS = [
    "https://1.1.1.1/dns-query?name={host}&type=A",        # Cloudflare (by IP, so it works even when DNS is broken)
    "https://8.8.8.8/resolve?name={host}&type=A",           # Google
    "https://1.0.0.1/dns-query?name={host}&type=A",
    "https://cloudflare-dns.com/dns-query?name={host}&type=A",
    "https://dns.google/resolve?name={host}&type=A",
]


def _patched_getaddrinfo(host, *args, **kwargs):
    ip = _overrides.get(host) if isinstance(host, str) else None
    return _orig_getaddrinfo(ip or host, *args, **kwargs)


socket.getaddrinfo = _patched_getaddrinfo


def system_resolves(host: str) -> bool:
    try:
        _orig_getaddrinfo(host, 443)
        return True
    except (socket.gaierror, OSError):
        return False


def doh_lookup(host: str) -> str:
    for tpl in DOH_ENDPOINTS:
        try:
            req = urllib.request.Request(tpl.format(host=host), headers={"accept": "application/dns-json"})
            with urllib.request.urlopen(req, timeout=8) as r:
                data = json.loads(r.read().decode())
            for ans in data.get("Answer", []):
                if ans.get("type") == 1 and ans.get("data"):
                    return ans["data"]
        except Exception as exc:  # try the next resolver
            log.debug("DoH %s failed: %s", tpl, exc)
    return ""


def ensure(host: str) -> tuple[bool, str]:
    """Make sure `host` can be resolved. Returns (ok, how)."""
    if host in _overrides:
        return True, f"{host} resolved through DNS-over-HTTPS ({_overrides[host]})"
    if system_resolves(host):
        return True, "system DNS"
    ip = doh_lookup(host)
    if not ip:
        return False, (f"Cannot resolve {host}: your DNS blocks it and DNS-over-HTTPS also failed. "
                       "Set Windows DNS to 1.1.1.1 / 8.8.8.8 or use another network.")
    with _lock:
        _overrides[host] = ip
    log.info("DNS fallback: %s -> %s (DNS-over-HTTPS)", host, ip)
    return True, f"{host} resolved through DNS-over-HTTPS ({ip}) because your system DNS failed"


def is_dns_error(exc: Exception) -> bool:
    s = str(exc).lower()
    return any(k in s for k in ("could not resolve host", "name resolution", "getaddrinfo failed", "nodename nor servname",
                                "name or service not known", "temporary failure in name resolution", "failed to resolve"))


def active() -> bool:
    return bool(_overrides)
