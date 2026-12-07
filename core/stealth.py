"""Polite, browser-like HTTP.

Why not only a random User-Agent?  Sites also check the TLS fingerprint,
header order and whether the headers match the browser the UA claims to be.
So each "browser profile" below is a complete, matching header set, a session
keeps ONE profile, and curl_cffi (when installed) makes the TLS handshake look
like that real browser. Plain `requests` is the fallback.
"""
from __future__ import annotations

import logging
import random
import threading
import time
from urllib.parse import urlparse

log = logging.getLogger(__name__)

try:  # browser-grade TLS fingerprint
    from curl_cffi import requests as cffi_requests  # type: ignore

    HAVE_CFFI = True
except Exception:  # pragma: no cover
    cffi_requests = None
    HAVE_CFFI = False

import requests as plain_requests

from . import dnsfix

_CHROME_HINTS = {
    "sec-ch-ua-mobile": "?0",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "Upgrade-Insecure-Requests": "1",
}

BROWSER_PROFILES: list[dict] = [
    {
        "name": "chrome-windows",
        "impersonate": "chrome",
        "headers": {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            "sec-ch-ua": '"Google Chrome";v="131", "Chromium";v="131", "Not_A Brand";v="24"',
            "sec-ch-ua-platform": '"Windows"',
            **_CHROME_HINTS,
        },
    },
    {
        "name": "chrome-mac",
        "impersonate": "chrome",
        "headers": {
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
            "Accept-Language": "en-GB,en;q=0.9",
            "sec-ch-ua": '"Google Chrome";v="131", "Chromium";v="131", "Not_A Brand";v="24"',
            "sec-ch-ua-platform": '"macOS"',
            **_CHROME_HINTS,
        },
    },
    {
        "name": "edge-windows",
        "impersonate": "edge",
        "headers": {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            "sec-ch-ua": '"Microsoft Edge";v="131", "Chromium";v="131", "Not_A Brand";v="24"',
            "sec-ch-ua-platform": '"Windows"',
            **_CHROME_HINTS,
        },
    },
    {
        "name": "safari-mac",
        "impersonate": "safari",
        "headers": {
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.1 Safari/605.1.15",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        },
    },
    {
        "name": "firefox-windows",
        "impersonate": "firefox",
        "headers": {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.5",
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "none",
            "Sec-Fetch-User": "?1",
            "Upgrade-Insecure-Requests": "1",
        },
    },
    {
        "name": "firefox-linux",
        "impersonate": "firefox",
        "headers": {
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.5",
            "Upgrade-Insecure-Requests": "1",
        },
    },
]

CAPTCHA_MARKERS = (
    "g-recaptcha", "hcaptcha", "cf-challenge", "are you a robot", "/captcha",
    "unusual traffic", "verify you are human", "challenge-platform",
)


class BlockedError(Exception):
    """The site answered with a CAPTCHA or a hard block. Stop this source."""


class HttpClient:
    """One session = one browser profile. Polite per-domain throttling and backoff."""

    _domain_lock = threading.Lock()
    _last_hit: dict[str, float] = {}

    def __init__(self, min_delay: float = 2.0, proxy: str = "", profile: dict | None = None,
                 user_agent: str = "", timeout: float = 25.0, force_plain: bool = False):
        self.min_delay = min_delay
        self.timeout = timeout
        self.profile = profile or random.choice(BROWSER_PROFILES)
        self.headers = dict(self.profile["headers"])
        if user_agent:  # pinned UA (X cookies) -> keep only generic headers
            self.headers = {"User-Agent": user_agent, "Accept-Language": "en-US,en;q=0.9",
                            "Accept": "*/*"}
        self.proxies = {"http": proxy, "https": proxy} if proxy else None
        if HAVE_CFFI and not user_agent and not force_plain and not dnsfix.active():
            try:
                self.session = cffi_requests.Session(impersonate=self.profile["impersonate"])
            except Exception:
                self.session = cffi_requests.Session(impersonate="chrome")
            self.backend = "curl_cffi"
        else:
            self.session = plain_requests.Session()
            self.backend = "requests"
        self.session.headers.update(self.headers)

    def _switch_to_plain(self) -> None:
        """libcurl (curl_cffi) uses its own DNS; after a DNS-over-HTTPS fix we need Python's resolver."""
        if self.backend != "requests":
            self.session = plain_requests.Session()
            self.session.headers.update(self.headers)
            self.backend = "requests"

    # -------------------------------------------------------------- throttle
    def _wait_turn(self, url: str) -> None:
        domain = urlparse(url).netloc
        with self._domain_lock:
            last = self._last_hit.get(domain, 0.0)
            wait = self.min_delay + random.uniform(0.2, 0.9 * self.min_delay + 0.3) - (time.time() - last)
            self._last_hit[domain] = time.time() + max(0.0, wait)
        if wait > 0:
            time.sleep(wait)

    # -------------------------------------------------------------- request
    def get(self, url: str, params: dict | None = None, headers: dict | None = None,
            retries: int = 4, check_captcha: bool = True, allow_redirects: bool = True):
        last_exc: Exception | None = None
        for attempt in range(retries):
            self._wait_turn(url)
            try:
                kw = dict(params=params, headers=headers, timeout=self.timeout,
                          allow_redirects=allow_redirects)
                if self.proxies:
                    kw["proxies"] = self.proxies
                resp = self.session.get(url, **kw)
            except Exception as exc:  # network error -> backoff
                last_exc = exc
                if dnsfix.is_dns_error(exc):
                    ok, how = dnsfix.ensure(urlparse(url).hostname or "")
                    if not ok:
                        raise RuntimeError(how) from exc
                    self._switch_to_plain()
                    continue
                time.sleep(min(60, 2 ** attempt * 2 + random.random()))
                continue
            if resp.status_code in (429, 500, 502, 503, 504):
                retry_after = resp.headers.get("Retry-After")
                delay = float(retry_after) if (retry_after or "").isdigit() else 2 ** attempt * 5
                log.warning("HTTP %s from %s, waiting %.0fs", resp.status_code, urlparse(url).netloc, delay)
                time.sleep(min(delay + random.uniform(0, 3), 120))
                last_exc = RuntimeError(f"HTTP {resp.status_code}")
                continue
            if check_captcha:
                if resp.status_code == 403:
                    raise BlockedError(f"{urlparse(url).netloc} refused the request (HTTP 403)")
                ctype = resp.headers.get("content-type", "text/html")
                head = resp.text[:8000].lower() if "text" in ctype or "html" in ctype else ""
                if any(m in head for m in CAPTCHA_MARKERS):
                    raise BlockedError(f"{urlparse(url).netloc} returned a CAPTCHA / bot check")
            return resp
        raise RuntimeError(f"Failed to fetch {url}: {last_exc}")

    def get_json(self, url: str, params: dict | None = None, **kw):
        resp = self.get(url, params=params, check_captcha=False, **kw)
        return resp.status_code, (resp.json() if resp.content else {})

    def get_bytes(self, url: str) -> bytes | None:
        try:
            resp = self.get(url, check_captcha=False, retries=2)
            if resp.status_code == 200:
                return resp.content
        except Exception as exc:
            log.debug("download failed %s: %s", url, exc)
        return None
