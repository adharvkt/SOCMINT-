"""X collector, fallback path: a real Chromium (Playwright) with your cookies.

It opens x.com search (Latest tab), scrolls, and captures the JSON the page
itself receives (SearchTimeline GraphQL). Reading the JSON is far more stable
than reading the page's HTML. Uses `patchright` (stealthier Playwright) when
installed.
"""
from __future__ import annotations

import os

import asyncio
import logging
import random
from urllib.parse import quote

from core.config import DATA_DIR, Settings
from core.schema import Interaction, Media, Post, parse_dt

from .base import CollectParams, CollectResult, Progress, noop_progress
from .x_twscrape import build_queries, cookie_dict

log = logging.getLogger(__name__)


def _playwright():
    try:
        from patchright.async_api import async_playwright  # type: ignore

        return async_playwright, "patchright"
    except Exception:
        from playwright.async_api import async_playwright  # type: ignore

        return async_playwright, "playwright"


class XPlaywrightCollector:
    platform = "x"

    def __init__(self, settings: Settings, headless: bool = True):
        self.s = settings
        self.headless = headless

    def collect(self, p: CollectParams, progress: Progress = noop_progress) -> CollectResult:
        res = CollectResult(platform=self.platform)
        from .x_twscrape import check_cookies

        if not self.s.x_cookies or check_cookies(self.s.x_cookies[0])[1]:
            res.status = "failed"
            res.warn("Browser fallback skipped: X_COOKIES is missing or damaged.")
            return res
        try:
            loop = asyncio.new_event_loop()
            loop.run_until_complete(self._collect(p, res, progress))
            loop.close()
        except Exception as exc:
            res.status = "failed"
            res.warn(f"Playwright X collector failed: {exc}. Run 'playwright install chromium' once.")
        return res

    async def _collect(self, p: CollectParams, res: CollectResult, progress: Progress) -> None:
        apw, name = _playwright()
        res.method = f"{name} (browser JSON capture)"
        captured: list[dict] = []

        async def on_response(resp):
            if "SearchTimeline" in resp.url and resp.status == 200:
                try:
                    captured.append(await resp.json())
                except Exception:
                    pass

        async with apw() as pw:
            browser = await pw.chromium.launch(headless=self.headless)
            ctx = await browser.new_context(
                user_agent=self.s.x_user_agent or None,
                viewport={"width": random.choice([1366, 1440, 1536, 1920]), "height": random.choice([768, 900, 864, 1080])},
                locale="en-US", timezone_id=os.getenv("BROWSER_TIMEZONE", "") or "UTC",
                proxy={"server": self.s.proxy} if self.s.proxy else None,
            )
            cookies = [{"name": k, "value": v, "domain": ".x.com", "path": "/", "secure": True, "httpOnly": k == "auth_token", "sameSite": "Lax"}
                       for k, v in cookie_dict(self.s.x_cookies[0]).items()]
            await ctx.add_cookies(cookies)
            page = await ctx.new_page()
            page.on("response", on_response)
            for q in build_queries(p):
                await page.goto(f"https://x.com/search?q={quote(q)}&src=typed_query&f=live", wait_until="domcontentloaded")
                await page.wait_for_timeout(4000)
                if "login" in page.url or "flow" in page.url:
                    res.status = "failed"
                    res.warn("X redirected to login: cookies expired. Export fresh cookies into config.env.")
                    break
                stale = 0
                scrolls = 60 if p.cap != float("inf") else 400
                for i in range(scrolls):
                    before = len(captured)
                    await page.mouse.wheel(0, random.randint(2500, 4200))
                    await page.wait_for_timeout(random.randint(1800, 3200))
                    n = sum(1 for _ in _iter_tweets(captured))
                    progress(f"X (browser): ~{n} posts seen", min(0.85, 0.1 + i / scrolls * 0.75))
                    stale = stale + 1 if len(captured) == before else 0
                    if n >= p.cap or stale >= 4:
                        break
                if not captured:
                    dbg = DATA_DIR / "debug"
                    dbg.mkdir(exist_ok=True)
                    try:
                        await page.screenshot(path=str(dbg / "x_search.png"))
                        body = (await page.inner_text("body"))[:400].lower()
                    except Exception:
                        body = ""
                    if "log in" in body or "sign in" in body or "login" in page.url:
                        res.status = "failed"
                        res.warn("X showed a login page: your cookies are not accepted. Export fresh auth_token and ct0.")
                    elif "no results" in body:
                        res.warn("X search worked but has no posts for this topic in the selected time. Try a longer time range.")
                    else:
                        res.warn(f"X page loaded but sent no search data. Screenshot saved: {dbg / 'x_search.png'}")
            await browser.close()

        seen = set()
        for t in _iter_tweets(captured):
            post, inter = graphql_tweet_to_post(t, p.topic)
            if not post or post.post_id in seen or not (p.start <= post.timestamp < p.end):
                continue
            seen.add(post.post_id)
            res.posts.append(post)
            res.interactions.extend(inter)
        res.stats["posts"] = len(res.posts)
        if not res.posts and res.status != "failed":
            res.warn("Browser fallback found no posts in range.")


def _iter_tweets(obj):
    """Walk any GraphQL JSON and yield tweet 'result' objects."""
    stack = [obj]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            tr = cur.get("tweet_results")
            if isinstance(tr, dict) and isinstance(tr.get("result"), dict):
                r = tr["result"]
                if r.get("__typename") == "TweetWithVisibilityResults":
                    r = r.get("tweet", {})
                if r.get("legacy"):
                    yield r
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)


def _user(result: dict) -> dict:
    u = (result.get("core", {}).get("user_results", {}) or {}).get("result", {}) or {}
    leg, core = u.get("legacy", {}) or {}, u.get("core", {}) or {}
    return {
        "id": u.get("rest_id", ""),
        "handle": core.get("screen_name") or leg.get("screen_name", ""),
        "name": core.get("name") or leg.get("name", ""),
        "created": core.get("created_at") or leg.get("created_at"),
        "followers": leg.get("followers_count"),
        "avatar": ((u.get("avatar") or {}).get("image_url") or leg.get("profile_image_url_https", "")).replace("_normal", "_200x200"),
        "badge": (str(leg.get("verified_type") or (u.get("verification") or {}).get("verified_type") or "").lower()
                  or ("blue" if u.get("is_blue_verified") else "")),
    }


def graphql_tweet_to_post(r: dict, topic: str) -> tuple[Post | None, list[Interaction]]:
    leg = r.get("legacy", {})
    u = _user(r)
    ts = parse_dt(leg.get("created_at"))
    if not ts or not u["id"]:
        return None, []
    text = (((r.get("note_tweet") or {}).get("note_tweet_results") or {}).get("result") or {}).get("text") or leg.get("full_text", "")
    ent = leg.get("entities", {}) or {}
    media = []
    for m in (leg.get("extended_entities", {}) or {}).get("media", []) or []:
        if m.get("type") == "photo":
            media.append(Media("photo", m.get("media_url_https", "")))
        else:
            vs = sorted([v for v in (m.get("video_info", {}) or {}).get("variants", []) if v.get("bitrate") is not None], key=lambda v: v["bitrate"])
            media.append(Media("video", vs[-1]["url"] if vs else ""))
            media.append(Media("thumbnail", m.get("media_url_https", "")))
    rt = ((leg.get("retweeted_status_result") or {}).get("result")) or {}
    qt = ((r.get("quoted_status_result") or {}).get("result")) or {}
    kind = "retweet" if rt else "quote" if qt else "reply" if leg.get("in_reply_to_status_id_str") else "post"
    akey = f"x:{u['id']}"
    post = Post(
        platform="x", post_id=r.get("rest_id", leg.get("id_str", "")), url=f"https://x.com/{u['handle']}/status/{r.get('rest_id')}",
        timestamp=ts, text=text, author_id=u["id"], author_handle=u["handle"], author_name=u["name"],
        author_created_at=parse_dt(u["created"]), author_followers=u["followers"], author_avatar_url=u["avatar"],
        kind=kind, lang=leg.get("lang", ""), likes=leg.get("favorite_count"),
        shares=(leg.get("retweet_count") or 0) + (leg.get("quote_count") or 0), replies=leg.get("reply_count"),
        views=int(r.get("views", {}).get("count")) if str(r.get("views", {}).get("count", "")).isdigit() else None,
        media=media, hashtags=[h.get("text", "").lower() for h in ent.get("hashtags", [])],
        mentions=[m.get("screen_name", "").lower() for m in ent.get("user_mentions", [])],
        urls=[x.get("expanded_url", "") for x in ent.get("urls", []) if x.get("expanded_url")],
        reply_to=leg.get("in_reply_to_status_id_str") or "", quote_of=qt.get("rest_id", ""), retweet_of=rt.get("rest_id", ""),
        source_query=topic, extra={"verified_type": u["badge"]} if u["badge"] else {},
    )
    inter = []
    for tgt, typ in ((rt, "retweet"), (qt, "quote")):
        if tgt:
            tu = _user(tgt)
            if tu["id"]:
                inter.append(Interaction("x", akey, f"x:{tu['id']}", typ, post.post_id, ts))
    if leg.get("in_reply_to_user_id_str"):
        inter.append(Interaction("x", akey, f"x:{leg['in_reply_to_user_id_str']}", "reply", post.post_id, ts))
    for m in ent.get("user_mentions", []):
        if m.get("id_str"):
            inter.append(Interaction("x", akey, f"x:{m['id_str']}", "mention", post.post_id, ts))
    return post, inter