"""Finds Telegram channels without an account or phone number.

1. Search-engine dorks (ddgs library -> DuckDuckGo/Bing/...; HTML fallback).
2. Telegago (Google Custom Search for Telegram) through a real browser, optional.
3. Likely channel names built from the topic (also catches impersonators).
4. t.me links found in X / YouTube posts (added by the pipeline).
5. Known channels from earlier runs (registry in SQLite).
"""
from __future__ import annotations

import logging
import re
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

from bs4 import BeautifulSoup

from core import cache
from core.stealth import BlockedError, HttpClient
from core.textutil import telegram_links

log = logging.getLogger(__name__)
TELEGAGO = "https://cse.google.com/cse?cx=006368593537057042503:efxu7xprihg"


def dork_queries(terms: list[str]) -> list[str]:
    qs = []
    for t in terms[:3]:
        t = t.lstrip("#")
        qs += [f'site:t.me "{t}"', f'site:t.me/s "{t}"', f'"t.me/" "{t}"']
    return list(dict.fromkeys(qs))


def search_engine(query: str, client: HttpClient, max_results: int = 25) -> tuple[list[str], list[str]]:
    """Returns (urls, warnings). Tries ddgs, then DuckDuckGo HTML, then Bing HTML."""
    key = f"se:{query}:{max_results}"
    hit = cache.cache_get(key, max_age=24 * 3600)
    if hit is not None:
        return hit, []
    warnings: list[str] = []
    urls: list[str] = []
    try:
        try:
            from ddgs import DDGS  # type: ignore
        except Exception:
            from duckduckgo_search import DDGS  # type: ignore
        with DDGS() as d:
            for r in d.text(query, max_results=max_results):
                u = r.get("href") or r.get("url")
                if u:
                    urls.append(u)
    except ImportError:
        pass
    except Exception as exc:
        warnings.append(f"ddgs: {exc}")
    if not urls:
        try:
            resp = client.get("https://html.duckduckgo.com/html/", params={"q": query})
            soup = BeautifulSoup(resp.text, "lxml")
            for a in soup.select("a.result__a"):
                href = a.get("href", "")
                if "uddg=" in href:
                    href = unquote(parse_qs(urlparse(href).query).get("uddg", [""])[0])
                urls.append(href)
        except BlockedError as exc:
            warnings.append(f"DuckDuckGo blocked: {exc}")
        except Exception as exc:
            warnings.append(f"DuckDuckGo HTML: {exc}")
    if not urls:
        try:
            resp = client.get("https://www.bing.com/search", params={"q": query, "count": 30})
            soup = BeautifulSoup(resp.text, "lxml")
            urls += [a.get("href", "") for a in soup.select("li.b_algo h2 a")]
        except BlockedError as exc:
            warnings.append(f"Bing blocked: {exc}")
        except Exception as exc:
            warnings.append(f"Bing HTML: {exc}")
    urls = [u for u in urls if u]
    if urls:
        cache.cache_set(key, urls)
    return urls, warnings


def telegago(query: str, headless: bool = True) -> tuple[list[str], list[str]]:
    """Telegago through Playwright (the CSE needs JavaScript). Optional, best effort."""
    try:
        from playwright.sync_api import sync_playwright  # type: ignore
    except Exception:
        return [], ["Playwright not installed: Telegago skipped."]
    urls: list[str] = []
    try:
        with sync_playwright() as pw:
            b = pw.chromium.launch(headless=headless)
            pg = b.new_page()
            pg.goto(f"{TELEGAGO}#gsc.tab=0&gsc.q={quote_plus(query)}", wait_until="domcontentloaded")
            pg.wait_for_timeout(4500)
            html = pg.content()
            b.close()
        if "captcha" in html.lower():
            return [], ["Telegago asked for a CAPTCHA - skipped."]
        soup = BeautifulSoup(html, "lxml")
        urls = [a.get("href", "") for a in soup.select("a.gs-title") if a.get("href")]
    except Exception as exc:
        return [], [f"Telegago failed: {exc}"]
    return urls, []


def name_candidates(topic: str) -> list[str]:
"""'Reliance Industries' -> relianceindustries, reliance_industries, relianceindustries_official, relianceindustriesnews ..."""
    base = re.sub(r"[^A-Za-z0-9 ]", " ", topic.lstrip("#@")).strip()
    base = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", base).lower()
    words = base.split()
    if not words:
        return []
    joined, under = "".join(words), "_".join(words)
    cands = [joined, under]
    for suf in ("official", "news", "updates", "support", "india", "help", "channel", "alerts"):
        cands += [f"{joined}{suf}", f"{joined}_{suf}", f"{under}_{suf}"]
    cands += [f"the{joined}", f"real{joined}"]
    return [c for c in dict.fromkeys(cands) if 5 <= len(c) <= 32 and c[0].isalpha()]


def channels_from_urls(urls: list[str]) -> list[str]:
    out = []
    for u in urls:
        for name, _ in telegram_links(u):
            out.append(name)
    return list(dict.fromkeys(out))


def discover(topic: str, terms: list[str], client: HttpClient, use_telegago: bool = True,
             progress=None) -> tuple[dict[str, str], list[str]]:
    """Returns ({channel: how_found}, warnings)."""
    found: dict[str, str] = {}
    warnings: list[str] = []
    for ch in cache.channels_for_topic(topic):
        found.setdefault(ch, "registry (earlier runs)")
    for i, q in enumerate(dork_queries(terms)):
        if progress:
            progress(f"Telegram discovery: search engines ({i + 1})", 0.05)
        urls, w = search_engine(q, client)
        warnings += w
        for ch in channels_from_urls(urls):
            found.setdefault(ch, "search engine")
    if use_telegago:
        urls, w = telegago(terms[0].lstrip("#") if terms else topic)
        warnings += w
        for ch in channels_from_urls(urls):
            found.setdefault(ch, "Telegago")
    if not topic.strip().startswith("#"):  # name guesses only make sense for brands / people, not hashtags
        for ch in name_candidates(topic)[:10]:
            found.setdefault(ch, "name guess")
    return found, list(dict.fromkeys(warnings))
