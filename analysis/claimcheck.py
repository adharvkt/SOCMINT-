"""Evidence search for the misinformation check (used by misinfo_check.py):

  1. Google Fact Check Tools API  - published fact-checks (key: FACT_CHECK_API_KEY or the YouTube key)
  2. Google News RSS search       - news coverage, no key needed (edition: NEWS_REGION)
  3. GDELT news search            - worldwide news coverage, no key needed
"""
from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse

from core import cache
from core.stealth import HttpClient

log = logging.getLogger(__name__)
FC_URL = "https://factchecktools.googleapis.com/v1alpha1/claims:search"

FACT_CHECKERS = ("altnews", "boomlive", "factly", "newschecker", "vishvasnews", "thequint.com/news/webqoof", "webqoof",
                 "factcrescendo", "newsmobile", "pib.gov.in", "factcheck", "fact-check", "snopes", "politifact", "fullfact",
                 "afp fact", "reuters fact", "leadstories", "logically", "newsmeter", "dfrac", "cyberpeace", "india today fact",
                 "aaj tak fact", "mathrubhumi fact", "onmanorama fact")
RELIABLE = ("reuters", "apnews", "associated press", "afp", "bbc", "aljazeera", "al jazeera", "thehindu", "the hindu",
            "indianexpress", "indian express", "hindustantimes", "hindustan times", "ndtv", "timesofindia", "times of india",
            "livemint", "mint", "economictimes", "economic times", "business standard", "theprint", "scroll.in", "the wire",
            "manorama", "mathrubhumi", "deccan herald", "news18", "indiatoday", "india today", "pti", "ani", "dw.com", "cnn",
            "nytimes", "washingtonpost", "theguardian", "the guardian", "bloomberg", "ft.com", "financial times", "wsj",
            "cnbc", "france24", "nikkei", "straitstimes", "gulfnews", "gulf news", "khaleejtimes", "pib.gov.in", ".gov",
            ".gov.in", ".nic.in", "who.int", "un.org", "rbi.org.in")
FALSE_WORDS = ("false", "fake", "misleading", "incorrect", "pants on fire", "altered", "no evidence", "unproven", "fabricated",
               "hoax", "scam", "doctored", "not true", "wrong", "distorted", "edited", "old video", "old image", "ai-generated",
               "ai generated", "deepfake", "satire", "missing context", "out of context")
TRUE_WORDS = ("true", "correct", "accurate", "mostly true")


def source_kind(source: str, url: str) -> str:
    s = f"{source} {url}".lower()
    if any(k in s for k in FACT_CHECKERS):
        return "fact-check"
    if any(k in s for k in RELIABLE):
        return "reliable news"
    return "other"


# ------------------------------------------------------------------------------------------------ evidence
def fact_checks(query: str, key: str, client: HttpClient) -> tuple[list[dict], str]:
    if not key or not query:
        return [], ""
    try:
        code, data = client.get_json(FC_URL, {"query": query[:150], "key": key, "pageSize": 8, "languageCode": "en"})
    except Exception as exc:
        return [], f"Fact-check search failed: {exc}"
    if code == 403:
        return [], ("Fact-check search skipped: enable 'Fact Check Tools API' for your Google Cloud key "
                    "(console.cloud.google.com > APIs & Services > Library > Fact Check Tools API > Enable).")
    if code != 200:
        return [], f"Fact-check API answered {code}."
    out = []
    for c in data.get("claims", [])[:8]:
        for r in c.get("claimReview", [])[:1]:
            out.append({"kind": "fact-check", "title": c.get("text", "")[:220], "source": r.get("publisher", {}).get("name", ""),
                        "url": r.get("url", ""), "date": (r.get("reviewDate") or "")[:10], "rating": r.get("textualRating", "")})
    return out, ""


def _news_region(q: str) -> dict:
    """NEWS_REGION in config.env, e.g. US:en, GB:en, IN:en, DE:de (default US:en)."""
    import os

    reg = (os.getenv("NEWS_REGION", "") or "US:en").strip()
    country, _, lang = reg.partition(":")
    lang = lang or "en"
    return {"q": q, "hl": f"{lang}-{country}" if lang == "en" else lang, "gl": country, "ceid": f"{country}:{lang}"}


def google_news(query: str, client: HttpClient, since: datetime | None = None) -> list[dict]:
    if not query:
        return []
    q = query + (f" after:{(since - timedelta(days=2)).strftime('%Y-%m-%d')}" if since else "")
    try:
        r = client.get("https://news.google.com/rss/search", params=_news_region(q),
                       check_captcha=False)
        root = ET.fromstring(r.content)
    except Exception as exc:
        log.info("Google News RSS failed: %s", exc)
        return []
    out = []
    for it in root.iter("item"):
        src_el = it.find("source")
        src = src_el.text if src_el is not None else ""
        src_url = src_el.get("url", "") if src_el is not None else ""
        title = re.sub(r"\s+-\s+[^-]+$", "", it.findtext("title", "")).strip()
        try:
            date = parsedate_to_datetime(it.findtext("pubDate", "")).strftime("%Y-%m-%d")
        except Exception:
            date = ""
        out.append({"kind": source_kind(src, src_url), "title": title, "source": src, "url": it.findtext("link", ""), "date": date})
        if len(out) >= 15:
            break
    return out


def gdelt(query: str, client: HttpClient, days: int = 14) -> list[dict]:
    if not query:
        return []
    try:
        code, data = client.get_json("https://api.gdeltproject.org/api/v2/doc/doc",
                                     {"query": query, "mode": "artlist", "format": "json", "maxrecords": 15,
                                      "timespan": f"{days}d", "sort": "hybridrel"})
    except Exception as exc:
        log.info("GDELT failed: %s", exc)
        return []
    out = []
    for a in (data or {}).get("articles", [])[:15] if code == 200 else []:
        dom = a.get("domain") or urlparse(a.get("url", "")).hostname or ""
        d = a.get("seendate", "")
        out.append({"kind": source_kind(dom, a.get("url", "")), "title": a.get("title", ""), "source": dom, "url": a.get("url", ""),
                    "date": f"{d[:4]}-{d[4:6]}-{d[6:8]}" if len(d) >= 8 else ""})
    return out


def gather_evidence(claim: str, query: str, fc_key: str, since: datetime | None) -> tuple[list[dict], list[str]]:
    key = f"evidence:{query}:{claim[:120]}"
    hit = cache.cache_get(key, max_age=3 * 3600)
    if hit is not None:
        return hit["ev"], hit["warn"]
    client = HttpClient(min_delay=0.5)
    warns = []
    fcs, w = fact_checks(claim or query, fc_key, client)
    if w:
        warns.append(w)
    if not fcs and query and query != claim:
        fcs, _ = fact_checks(query, fc_key, client)
    news = google_news(query, client, since) + gdelt(query, client)
    seen, ev = set(), []
    for e in fcs + sorted(news, key=lambda x: {"fact-check": 0, "reliable news": 1, "other": 2}[x["kind"]]):
        k = (e["title"].lower()[:80], e["source"])
        if e["title"] and k not in seen:
            seen.add(k)
            ev.append(e)
    ev = ev[:25]
    cache.cache_set(key, {"ev": ev, "warn": warns})
    return ev, warns


# ------------------------------------------------------------------------------------------------ verdict
def _overlap(a: str, b: str) -> float:
    wa = {w for w in re.findall(r"[a-z0-9]{4,}", a.lower())}
    wb = {w for w in re.findall(r"[a-z0-9]{4,}", b.lower())}
    return len(wa & wb) / max(1, len(wa))


def _label_value(label: str):
    from .details import extract

    f = extract(label if not label.startswith("$") else label)
    if f:
        return f[0]["value"]
    m = re.match(r"([\d.]+)", label)
    return float(m.group(1)) if m else None


def details_ahead(since, ev):
    from .details import ahead_of_sources

    return ahead_of_sources(since, ev) if since else ""




