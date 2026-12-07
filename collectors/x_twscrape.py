"""X collector, main path: twscrape (free, uses your burner account session).

- Cookies first (no password login => fewer verification checks).
- Several burner accounts take turns (twscrape account pool).
- User-Agent pinned to the browser the cookies came from.
- Slow, capped, and stops cleanly when the account is locked.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import timedelta

from core.config import DATA_DIR, Settings
from core.schema import Interaction, Media, Post, parse_dt
from core.textutil import extract_hashtags, topic_terms

from .base import CollectParams, CollectResult, Progress, noop_progress

log = logging.getLogger(__name__)


NEEDED_COOKIES = ("auth_token", "ct0")


def _pairs(raw: str) -> dict[str, str]:
    raw = (raw or "").strip().strip('"').strip("'")
    if raw.startswith("[") or raw.startswith("{"):
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                data = [{"name": k, "value": v} for k, v in data.items()]
            return {str(c["name"]).strip(): str(c["value"]).strip() for c in data if isinstance(c, dict) and c.get("name")}
        except Exception:
            pass
    out = {}
    for part in raw.split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def check_cookies(raw: str) -> tuple[str, list[str]]:
    """Keeps only auth_token and ct0 and checks them. Returns (clean 'k=v; k=v', problems)."""
    pairs = _pairs(raw)
    problems: list[str] = []
    clean = {}
    for name in NEEDED_COOKIES:
        v = pairs.get(name, "")
        if not v:
            problems.append(f"'{name}' is missing. Copy it from DevTools > Application > Cookies > https://x.com.")
            continue
        if "\u2026" in v or "..." in v or not v.isascii() or not re.fullmatch(r"[A-Za-z0-9%_\-]+", v):
            problems.append(f"'{name}' looks cut or damaged (it contains '…', spaces or symbols). Double-click the value in "
                            "DevTools and copy it again in full.")
            continue
        if name == "auth_token" and len(v) < 30:
            problems.append("'auth_token' is too short - copy the full value.")
            continue
        clean[name] = v
    return "; ".join(f"{k}={v}" for k, v in clean.items()), problems


def normalize_cookies(raw: str) -> str:
    return check_cookies(raw)[0]


def cookie_dict(raw: str) -> dict[str, str]:
    return _pairs(normalize_cookies(raw))


def build_queries(p: CollectParams) -> list[str]:
    terms = topic_terms(p.topic, p.extra_terms)
    variants: list[str] = []
    for t in terms[:4]:
        if t.startswith("#") or t.startswith("@"):
            variants.append(t)
        elif " " in t:
            variants.append(f'"{t}"')
        else:
            variants.append(t)
    base = " OR ".join(dict.fromkeys(variants))
    since = p.start.strftime("%Y-%m-%d")
    until = (p.end + timedelta(days=1)).strftime("%Y-%m-%d")  # X 'until' is exclusive; we filter exactly later
    return [f"({base}) since:{since} until:{until}"]


class XTwscrapeCollector:
    platform = "x"

    def __init__(self, settings: Settings):
        self.s = settings
        self.db_path = str(DATA_DIR / "x_accounts.db")

    def available(self) -> bool:
        try:
            import twscrape  # noqa: F401

            return True
        except Exception:
            return False

    async def _api(self):
        from twscrape import API  # type: ignore

        api = API(self.db_path, proxy=self.s.proxy or None)
        try:
            existing = {a.username for a in await api.pool.get_all()}
        except Exception:
            existing = set()
        import hashlib

        from core import cache

        for i, raw in enumerate(self.s.x_cookies):
            label = (self.s.x_username if i == 0 and self.s.x_username else f"burner{i + 1}")
            if check_cookies(raw)[1]:
                continue
            fp = hashlib.sha256(normalize_cookies(raw).encode()).hexdigest()
            if label in existing:
                if cache.cache_get(f"xcookie:{label}") == fp:
                    continue  # same cookies -> keep twscrape's rate-limit state
                try:  # cookies were replaced in config.env -> re-add the account
                    await api.pool.delete_accounts([label])
                except Exception:
                    continue
            cache.cache_set(f"xcookie:{label}", fp)
            await api.pool.add_account(label, self.s.x_password if i == 0 else "x", self.s.x_email if i == 0 else "x@x.x",
                                       self.s.x_email_password if i == 0 else "x",
                                       user_agent=self.s.x_user_agent or None, cookies=normalize_cookies(raw))
        if not self.s.x_cookies and self.s.x_username and self.s.x_password and self.s.x_username not in existing:
            await api.pool.add_account(self.s.x_username, self.s.x_password, self.s.x_email, self.s.x_email_password,
                                       user_agent=self.s.x_user_agent or None)
            await api.pool.login_all()
        return api

    # ------------------------------------------------------------------ health
    def health(self) -> tuple[bool, str]:
        if not self.s.has_x:
            return False, "No X cookies or login in config.env."
        if self.s.x_cookies:
            _, probs = check_cookies(self.s.x_cookies[0])
            if probs:
                return False, "X_COOKIES problem: " + " ".join(probs)
        if not self.available():
            return False, "twscrape is not installed (pip install twscrape). Playwright fallback will be used."
        if not self.s.x_user_agent:
            note = " Tip: set X_USER_AGENT to the browser the cookies came from."
        else:
            note = ""

        async def _check():
            api = await self._api()
            info = await api.pool.accounts_info()
            active = [a for a in info if a.get("active")]
            return active, info

        try:
            active, info = asyncio.run(_check())
            if not active:
                return False, f"No active X account in the pool ({len(info)} configured). Re-import fresh cookies.{note}"
            return True, f"{len(active)} active X account(s).{note}"
        except Exception as exc:
            return False, f"X account check failed: {exc}"

    # ------------------------------------------------------------------ collect
    def collect(self, p: CollectParams, progress: Progress = noop_progress) -> CollectResult:
        res = CollectResult(platform=self.platform, method="twscrape")
        if self.s.x_cookies:
            _, probs = check_cookies(self.s.x_cookies[0])
            if probs:
                res.status = "failed"
                for pr in probs:
                    res.warn("X_COOKIES: " + pr)
                res.warn("Fix X_COOKIES in config.env (format: auth_token=xxxx; ct0=yyyy) and run again.")
                return res
        if not self.s.x_user_agent:
            res.warn("X_USER_AGENT is empty - X may end the session. Paste your browser's User-Agent into config.env.")
        try:
            asyncio.run(self._collect(p, res, progress))
        except RuntimeError as exc:
            if "event loop" in str(exc):
                loop = asyncio.new_event_loop()
                loop.run_until_complete(self._collect(p, res, progress))
                loop.close()
            else:
                res.status = "failed"
                res.warn(f"twscrape error: {exc}")
        except Exception as exc:
            res.status = "failed"
            res.warn(f"twscrape error: {exc}")
        return res

    async def _collect(self, p: CollectParams, res: CollectResult, progress: Progress) -> None:
        api = await self._api()
        seen: set[str] = set()
        for q in build_queries(p):
            progress(f"X: searching {q[:80]}", 0.1)
            n = 0
            async for tw in api.search(q, limit=p.max_posts if p.max_posts > 0 else -1, kv={"product": "Latest"}):
                post = tweet_to_post(tw, p.topic)
                if post is None or post.post_id in seen:
                    continue
                seen.add(post.post_id)
                if not (p.start <= post.timestamp < p.end):
                    continue
                res.posts.append(post)
                res.interactions.extend(tweet_interactions(tw, post))
                n += 1
                if n % 50 == 0:
                    progress(f"X: {n} posts collected", 0.4)
                if n >= p.cap:
                    break
        if not res.posts:
            res.warn("X returned no posts. The account may be rate-limited/locked, or the topic has no posts in range.")

        # amplification: who retweeted the most-shared posts
        top = sorted(res.posts, key=lambda x: x.shares or 0, reverse=True)[:8]
        for i, post in enumerate(top):
            if (post.shares or 0) < 3:
                continue
            progress(f"X: reading retweeters of top post {i + 1}/{len(top)}", 0.85 + i * 0.015)
            try:
                async for u in api.retweeters(int(post.post_id), limit=60):
                    res.interactions.append(Interaction("x", f"x:{u.id}", post.account_key, "retweet", post.post_id, post.timestamp))
                    res.stats.setdefault("retweeter_profiles", {})[f"x:{u.id}"] = _user_dict(u)
            except Exception as exc:
                res.warn(f"Could not read retweeters: {exc}")
                break
        res.stats["posts"] = len(res.posts)


def _user_dict(u) -> dict:
    return {"handle": getattr(u, "username", ""), "created": str(getattr(u, "created", "")),
            "followers": getattr(u, "followersCount", None), "avatar": getattr(u, "profileImageUrl", "")}


def tweet_to_post(tw, topic: str) -> Post | None:
    """Converts a twscrape Tweet into our Post. Defensive: fields differ between versions."""
    g = lambda o, a, d=None: getattr(o, a, d) if o is not None else d  # noqa: E731
    user = g(tw, "user")
    ts = parse_dt(g(tw, "date"))
    if not ts or user is None:
        return None
    kind = "post"
    rt = g(tw, "retweetedTweet")
    qt = g(tw, "quotedTweet")
    if rt is not None:
        kind = "retweet"
    elif qt is not None:
        kind = "quote"
    elif g(tw, "inReplyToTweetId"):
        kind = "reply"
    media = []
    m = g(tw, "media")
    for ph in (g(m, "photos", []) or []):
        media.append(Media("photo", g(ph, "url", "")))
    for vd in (g(m, "videos", []) or []) + (g(m, "animated", []) or []):
        variants = sorted([v for v in (g(vd, "variants", []) or []) if g(v, "url")], key=lambda v: g(v, "bitrate", 0) or 0)
        media.append(Media("video", g(variants[-1], "url", "") if variants else g(vd, "thumbnailUrl", "")))
        if g(vd, "thumbnailUrl"):
            media.append(Media("thumbnail", g(vd, "thumbnailUrl")))
    text = g(tw, "rawContent", "") or ""
    links = [g(l_, "url", "") for l_ in (g(tw, "links", []) or [])]
    return Post(
        platform="x", post_id=str(g(tw, "id")), url=g(tw, "url", "") or f"https://x.com/{g(user, 'username')}/status/{g(tw, 'id')}",
        timestamp=ts, text=text, author_id=str(g(user, "id")), author_handle=g(user, "username", ""),
        author_name=g(user, "displayname", ""), author_created_at=parse_dt(g(user, "created")),
        author_followers=g(user, "followersCount"), author_avatar_url=(g(user, "profileImageUrl", "") or "").replace("_normal", "_200x200"),
        kind=kind, lang=g(tw, "lang", "") or "", likes=g(tw, "likeCount"), shares=(g(tw, "retweetCount", 0) or 0) + (g(tw, "quoteCount", 0) or 0),
        replies=g(tw, "replyCount"), views=g(tw, "viewCount"), media=media,
        hashtags=[h.lower() for h in (g(tw, "hashtags", []) or [])] or extract_hashtags(text),
        mentions=[g(u, "username", "").lower() for u in (g(tw, "mentionedUsers", []) or [])],
        urls=[u for u in links if u], reply_to=str(g(tw, "inReplyToTweetId") or ""),
        quote_of=str(g(qt, "id", "") or ""), retweet_of=str(g(rt, "id", "") or ""), source_query=topic,
        extra={"author_following": g(user, "friendsCount"), "author_posts": g(user, "statusesCount"),
               "author_verified": bool(g(user, "verified", False) or g(user, "blue", False)),
               "verified_type": _badge(user)},
    )


def _badge(user) -> str:
    """X badge: 'government' (grey), 'business' (gold), 'blue' (paid subscription) or ''."""
    g = lambda a: getattr(user, a, None) if user is not None else None  # noqa: E731
    bt = str(g("blueType") or g("verifiedType") or "").lower()
    if bt in ("government", "business"):
        return bt
    if g("blue"):
        return "blue"
    return "legacy" if g("verified") else ""


def tweet_interactions(tw, post: Post) -> list[Interaction]:
    out = []
    g = lambda o, a, d=None: getattr(o, a, d) if o is not None else d  # noqa: E731
    for attr, typ in (("retweetedTweet", "retweet"), ("quotedTweet", "quote")):
        tgt = g(tw, attr)
        if tgt is not None and g(tgt, "user") is not None:
            out.append(Interaction("x", post.account_key, f"x:{g(g(tgt, 'user'), 'id')}", typ, post.post_id, post.timestamp))
    ru = g(tw, "inReplyToUser")
    if ru is not None and g(ru, "id"):
        out.append(Interaction("x", post.account_key, f"x:{g(ru, 'id')}", "reply", post.post_id, post.timestamp))
    for u in g(tw, "mentionedUsers", []) or []:
        if g(u, "id"):
            out.append(Interaction("x", post.account_key, f"x:{g(u, 'id')}", "mention", post.post_id, post.timestamp))
    return out