"""Credential check: is everything in config.env filled in correctly and accepted by the service?

Used by the app ("Check credentials") and `python cli.py health`.
Each result: (status, config.env name, message). status: "ok", "warn" (empty / optional) or "fail".
Keys and cookies are never shown - at most their last 4 characters.
"""
from __future__ import annotations

import os
import re
from concurrent.futures import ThreadPoolExecutor

import requests

from core.config import ROOT, Settings

X_BEARER = ("AAAAAAAAAAAAAAAAAAAAANRILgAAAAAAnNwIzUejRCOuH5E6I8xnZz4puTs%3D"
            "1Zv7ttfk8LF81IUq16cHjhLTvJu4FA33AGWWjCpTnA")  # public token of the x.com web app
DEFAULT_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/131.0.0.0 Safari/537.36")


def _proxies(s: Settings):
    return {"http": s.proxy, "https": s.proxy} if s.proxy else None


# ------------------------------------------------------------------------------------------------ checks
def check_file():
    if not (ROOT / "config.env").exists():
        return "fail", "Not found"
    return "ok", "OK"


def check_youtube(s: Settings):
    key = s.youtube_api_key
    if not key:
        return "warn", "Empty"
    try:
        r = requests.get("https://www.googleapis.com/youtube/v3/videos", params={"part": "id", "id": "dQw4w9WgXcQ", "key": key},
                         timeout=20, proxies=_proxies(s))
    except Exception as exc:
        return "fail", "No connection"
    from core import cache

    cache.quota_add(1)
    if r.status_code == 200:
        return "ok", f"OK ({cache.quota_used()} / {s.youtube_daily_unit_budget} quota used today)"
    err = r.json().get("error", {}) if r.headers.get("content-type", "").startswith("application/json") else {}
    reason = (err.get("errors") or [{}])[0].get("reason", "") or str(r.status_code)
    short = {"keyInvalid": "Wrong key", "quotaExceeded": "Quota used up (resets daily)",
             "accessNotConfigured": "API not enabled", "forbidden": "Key restricted"}
    return "fail", short.get(reason, f"Refused ({reason})")


def check_x_cookie(raw: str, ua: str, s: Settings):
    from collectors.x_twscrape import check_cookies, cookie_dict

    _, problems = check_cookies(raw)
    if problems:
        return "fail", "Cut or missing (auth_token / ct0)"
    ck = cookie_dict(raw)
    headers = {"authorization": f"Bearer {X_BEARER}", "x-csrf-token": ck["ct0"], "user-agent": ua or DEFAULT_UA,
               "x-twitter-auth-type": "OAuth2Session", "x-twitter-active-user": "yes"}
    # X moves its internal API now and then: try the known addresses until one answers
    r, last_err = None, None
    for url in ("https://api.x.com/1.1/account/settings.json", "https://x.com/i/api/1.1/account/settings.json",
                "https://api.twitter.com/1.1/account/settings.json"):
        try:
            r = requests.get(url, headers=headers, cookies=ck, timeout=20, proxies=_proxies(s))
        except Exception as exc:
            last_err = exc
            continue
        if r.status_code != 404:
            break
    if r is None:
        return "fail", "No connection"
    if r.status_code == 404:
        return "ok", "OK"
    if r.status_code == 200:
        name = (r.json() or {}).get("screen_name", "")
        return "ok", f"OK (@{name})" if name else "OK"
    codes = []
    try:
        codes = [e.get("code") for e in r.json().get("errors", [])]
    except Exception:
        pass
    if 326 in codes:
        return "fail", "Account locked"
    if 64 in codes:
        return "fail", "Account suspended"
    if r.status_code in (401, 403) or 32 in codes or 353 in codes:
        return "fail", "Expired - copy fresh cookies"
    if r.status_code == 429:
        return "warn", "OK (rate limited now)"
    return "fail", f"Error {r.status_code}"


def check_x_ua(s: Settings):
    ua = s.x_user_agent
    if not ua:
        return "warn", "Empty"
    if not ua.startswith("Mozilla/5.0") or not re.search(r"(Chrome|Firefox|Safari|Edg)/\d+", ua):
        return "fail", "Not a browser User-Agent"
    return "ok", "OK"


def check_x_login(s: Settings):
    filled = [bool(s.x_username), bool(s.x_password)]
    if not any(filled):
        return "warn", "Empty (optional)"
    if not all(filled):
        return "fail", "Fill in both"
    return "ok", "OK"


def check_gemini(s: Settings, key: str | None = None):
    """Checks the key and model with a 'model info' request (uses no quota), then a tiny real answer.
    The answer needs room: newer Gemini models 'think' first, and a too-small limit returns nothing."""
    key = key if key is not None else s.gemini_api_key.split(",")[0]
    if not key:
        return "warn", "Empty (optional)"
    model = s.gemini_model or "gemini-flash-latest"
    try:
        r = requests.get(f"https://generativelanguage.googleapis.com/v1beta/models/{model}",
                         headers={"x-goog-api-key": key}, timeout=20, proxies=_proxies(s))
    except Exception:
        return "fail", "No connection"
    body = r.text
    if r.status_code == 400 and ("API_KEY_INVALID" in body or "API key not valid" in body):
        return "fail", "Wrong key"
    if r.status_code == 403:
        return "fail", "Key refused (API not enabled)"
    model_note = "" if r.status_code == 200 else f" (model '{model}' not found)"
    from analysis.ai import Gemini

    g = Gemini(key, s.gemini_model)
    out = g.ask_json('Reply with this JSON only: {"ok": true}', max_tokens=2048)
    if isinstance(out, dict) and out.get("ok"):
        if g.model_used and g.model_used != model:
            return "ok", f"OK (using {g.model_used})"
        return "ok", "OK"
    err = "; ".join(g.errors[-1:])
    if "429" in err or "quota" in err.lower() or "RESOURCE_EXHAUSTED" in err:
        return "warn", "Key OK - quota busy now, try later"
    if r.status_code == 200:
        return "ok", "Key OK" + model_note
    return "fail", "Not working" + model_note


def check_factcheck(s: Settings):
    key = s.fact_check_api_key
    if not key:
        return "warn", "Empty (optional)"
    try:
        r = requests.get("https://factchecktools.googleapis.com/v1alpha1/claims:search",
                         params={"query": "vaccine", "key": key, "pageSize": 1}, timeout=20, proxies=_proxies(s))
    except Exception as exc:
        return "fail", "No connection"
    if r.status_code == 200:
        return "ok", "OK"
    if r.status_code == 403:
        return "fail", "API not enabled"
    return "fail", f"Error {r.status_code}"


def check_proxy(s: Settings):
    if not s.proxy:
        return "warn", "Empty (optional)"
    try:
        r = requests.get("https://www.google.com/generate_204", proxies=_proxies(s), timeout=15)
        return ("ok", "OK") if r.status_code in (200, 204) else ("fail", f"Error {r.status_code}")
    except Exception as exc:
        return "fail", "Not working"


def _safe(fn):
    try:
        return fn()
    except Exception as exc:
        return "fail", "Error"


def run_all(s: Settings) -> list[tuple[str, str, str]]:
    """Checks every credential in config.env (in parallel, a few seconds)."""
    jobs = [("config.env", check_file),
            ("YOUTUBE_API_KEY", lambda: check_youtube(s))]
    cookie_names = ["X_COOKIES", "X_COOKIES_2", "X_COOKIES_3"]
    if not s.x_cookies:
        jobs.append(("X_COOKIES", lambda: ("warn" if s.x_username else "fail", "Empty")))
    for name, raw in zip(cookie_names, s.x_cookies):
        jobs.append((name, lambda raw=raw: check_x_cookie(raw, s.x_user_agent, s)))
    jobs += [("X_USER_AGENT", lambda: check_x_ua(s)),
             ("X_USERNAME / X_PASSWORD", lambda: check_x_login(s)),
             ("GEMINI_API_KEY", lambda: check_gemini(s, os.getenv("GEMINI_API_KEY", "").strip()))]
    for name in ("GEMINI_API_KEY_2", "GEMINI_API_KEY_3"):
        if os.getenv(name, "").strip():
            jobs.append((name, lambda name=name: check_gemini(s, os.getenv(name, "").strip())))
    jobs += [
             ("FACT_CHECK_API_KEY", lambda: check_factcheck(s)),
             ("PROXY", lambda: check_proxy(s))]
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = [(n, ex.submit(_safe, fn)) for n, fn in jobs]
        return [(f.result()[0], n, f.result()[1]) for n, f in futs]