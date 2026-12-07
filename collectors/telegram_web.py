"""Telegram collector - no account, no phone number.

Reads the public web preview https://t.me/s/<channel> (server-rendered HTML).
Searches INSIDE each channel with ?q=<keyword> instead of downloading whole
histories, follows 'Forwarded from' / @mentions / t.me links (snowball), and
keeps a registry of channels so coverage grows run after run.
"""
from __future__ import annotations

import logging
import re
from collections import deque
from datetime import datetime

from bs4 import BeautifulSoup

from core import cache, dnsfix
from core.config import Settings
from core.schema import Interaction, Media, Post, parse_dt
from core.stealth import BlockedError, HttpClient
from core.textutil import extract_hashtags, extract_mentions, matches_topic, parse_count, telegram_links, topic_terms

from . import discovery
from .base import CollectParams, CollectResult, Progress, noop_progress

log = logging.getLogger(__name__)
BG_URL = re.compile(r"background-image:\s*url\(['\"]?([^'\")]+)")
INVITE_RE = re.compile(r"(?:https?://)?t\.me/(?:\+|joinchat/)[A-Za-z0-9_-]{10,}")


def parse_channel_page(html: str, channel: str) -> dict:
    """Parses one t.me/s/<channel> page -> {'info': {...}, 'posts': [dict, ...]}."""
    soup = BeautifulSoup(html, "lxml")
    info = {"username": channel.lower(), "title": "", "avatar": "", "subscribers": None, "has_preview": False,
            "verified": bool(soup.select_one(".tgme_channel_info_header_title .verified-icon, .tgme_header_title .verified-icon, "
                                             ".tgme_widget_message_owner_name .verified-icon"))}
    t = soup.select_one(".tgme_channel_info_header_title")
    if t:
        info["title"] = t.get_text(" ", strip=True)
        info["has_preview"] = True
    av = soup.select_one(".tgme_channel_info_header .tgme_page_photo_image img, .tgme_page_photo_image img")
    if av and av.get("src"):
        info["avatar"] = av["src"]
    for c in soup.select(".tgme_channel_info_counter"):
        typ = c.select_one(".counter_type")
        val = c.select_one(".counter_value")
        if typ and val and "subscriber" in typ.get_text().lower():
            info["subscribers"], _ = parse_count(val.get_text())
    posts = []
    for m in soup.select("div.tgme_widget_message[data-post]"):
        info["has_preview"] = True
        data_post = m.get("data-post", "")
        if "/" not in data_post:
            continue
        ch, pid = data_post.split("/", 1)
        tm = m.select_one("a.tgme_widget_message_date time, time[datetime]")
        ts = parse_dt(tm.get("datetime")) if tm else None
        txt_el = m.select_one(".tgme_widget_message_text")
        text = txt_el.get_text("\n", strip=True) if txt_el else ""
        links = [a.get("href", "") for a in (txt_el.select("a[href]") if txt_el else [])]
        views, approx = parse_count((m.select_one(".tgme_widget_message_views") or _Empty()).get_text())
        fwd_a = m.select_one("a.tgme_widget_message_forwarded_from_name")
        fwd_span = m.select_one(".tgme_widget_message_forwarded_from_name")
        forwarded = fwd_a.get("href", "") if fwd_a else (fwd_span.get_text(" ", strip=True) if fwd_span else "")
        reply = m.select_one("a.tgme_widget_message_reply")
        media = []
        for ph in m.select("a.tgme_widget_message_photo_wrap"):
            mm = BG_URL.search(ph.get("style", ""))
            if mm:
                media.append({"type": "photo", "url": mm.group(1)})
        for vd in m.select("video.tgme_widget_message_video"):
            if vd.get("src"):
                media.append({"type": "video", "url": vd["src"]})
        for th in m.select(".tgme_widget_message_video_thumb"):
            mm = BG_URL.search(th.get("style", ""))
            if mm:
                media.append({"type": "thumbnail", "url": mm.group(1)})
        if m.select_one(".tgme_widget_message_video_player") and not any(x["type"] == "video" for x in media):
            media.append({"type": "video", "url": f"https://t.me/{ch}/{pid}"})
        reactions = 0
        for r in m.select(".tgme_reaction"):
            num = re.findall(r"[\d.,]+[KMB]?", r.get_text(" ", strip=True))
            if num:
                v, a2 = parse_count(num[-1])
                reactions += v or 0
                approx = approx or a2
        author_sig = m.select_one(".tgme_widget_message_from_author")
        posts.append({
            "channel": ch.lower(), "id": pid, "ts": ts, "text": text, "links": links, "views": views,
            "approx": approx, "forwarded": forwarded, "reply": reply.get("href", "") if reply else "",
            "media": media, "reactions": reactions or None,
            "signature": author_sig.get_text(strip=True) if author_sig else "",
        })
    return {"info": info, "posts": posts}


class _Empty:
    def get_text(self, *a, **k):
        return ""


class TelegramCollector:
    platform = "telegram"

    def __init__(self, settings: Settings):
        self.s = settings
        self.http = HttpClient(min_delay=max(1.5, settings.request_min_delay), proxy=settings.proxy)
        self.disc_http = HttpClient(min_delay=max(4.0, settings.request_min_delay * 2), proxy=settings.proxy)

    def _dns(self) -> tuple[bool, str]:
        ok, how = dnsfix.ensure("t.me")
        if ok and dnsfix.active():
            self.http._switch_to_plain()
            self.disc_http._switch_to_plain()
        return ok, how

    def health(self) -> tuple[bool, str]:
        ok, how = self._dns()
        if not ok:
            return False, how
        try:
            r = self.http.get("https://t.me/s/telegram")
            ok = "tgme_widget_message" in r.text
            note = "" if how == "system DNS" else f" ({how})"
            return ok, ("t.me web preview reachable." if ok else "t.me answered but preview HTML looks different.") + note
        except Exception as exc:
            return False, f"t.me not reachable: {exc}"

    def fetch(self, channel: str, q: str | None = None, before: str | None = None) -> dict:
        params = {}
        if q:
            params["q"] = q
        if before:
            params["before"] = before
        r = self.http.get(f"https://t.me/s/{channel}", params=params or None)
        return parse_channel_page(r.text, channel)

    def collect(self, p: CollectParams, progress: Progress = noop_progress,
                extra_channels: dict[str, str] | None = None, use_telegago: bool = True) -> CollectResult:
        res = CollectResult(platform=self.platform, method="t.me/s web preview")
        ok, how = self._dns()
        if not ok:
            res.status = "failed"
            res.warn(how)
            return res
        if how != "system DNS":
            res.stats["dns"] = how
        terms = topic_terms(p.topic, p.extra_terms)
        search_terms = list(dict.fromkeys(t.lstrip("#@") for t in terms))[:2]

        progress("Telegram: discovering channels", 0.02)
        candidates: dict[str, str] = {}
        for s in p.telegram_seeds:
            s = s.strip().lstrip("@").split("/")[-1]
            if s:
                candidates[s.lower()] = "seed (you)"
        for ch, how in (extra_channels or {}).items():
            candidates.setdefault(ch.lower(), how)
        try:
            found, warns = discovery.discover(p.topic, terms, self.disc_http, use_telegago=use_telegago, progress=progress)
            for ch, how in found.items():
                candidates.setdefault(ch, how)
            for w in warns:
                res.warn(w)
        except Exception as exc:
            res.warn(f"Discovery error: {exc}")
        res.stats["candidates"] = len(candidates)

        queue = deque((ch, how, 0) for ch, how in candidates.items())
        visited: set[str] = set()
        seen_posts: set[str] = set()
        checked = 0
        channel_meta: dict[str, dict] = {}
        while queue and checked < self.s.telegram_max_channels and len(res.posts) < p.cap:
            ch, how, hop = queue.popleft()
            if ch in visited:
                continue
            visited.add(ch)
            checked += 1
            progress(f"Telegram: channel {checked} @{ch} ({how})", min(0.9, 0.1 + 0.8 * checked / self.s.telegram_max_channels))
            hit = False
            try:
                for term in search_terms:
                    before = None
                    for _page in range(8):
                        page = self.fetch(ch, q=term, before=before)
                        info = page["info"]
                        if not info["has_preview"]:
                            cache.channel_upsert(ch, source=how, has_preview=False)
                            raise _NoPreview()
                        channel_meta[ch] = info
                        if not page["posts"]:
                            break
                        oldest = None
                        for raw in page["posts"]:
                            oldest = raw["ts"] if (oldest is None or (raw["ts"] and raw["ts"] < oldest)) else oldest
                            key = f"{raw['channel']}/{raw['id']}"
                            if key in seen_posts or not raw["ts"] or not (p.start <= raw["ts"] < p.end):
                                continue
                            if not matches_topic(raw["text"], terms) and not any(matches_topic(l_, terms) for l_ in raw["links"]):
                                continue
                            seen_posts.add(key)
                            post = self._to_post(raw, info, p.topic)
                            res.posts.append(post)
                            res.interactions.extend(self._interactions(post, raw))
                            hit = True
                            for name, how2 in self._snowball(raw):
                                if hop + 1 <= self.s.telegram_snowball_hops and name not in visited:
                                    queue.append((name, how2, hop + 1))
                            for inv in INVITE_RE.findall(raw["text"] + " " + " ".join(raw["links"])):
                                res.leads.append(inv)
                        ids = [int(x["id"]) for x in page["posts"] if x["id"].isdigit()]
                        if not ids or (oldest and oldest < p.start):
                            break
                        before = str(min(ids))
                cache.channel_upsert(ch, source=how, title=channel_meta.get(ch, {}).get("title", ""), hit=hit,
                                     has_preview=True, subscribers=channel_meta.get(ch, {}).get("subscribers"),
                                     topic=p.topic if hit else "")
            except _NoPreview:
                continue
            except BlockedError as exc:
                res.warn(f"Telegram blocked requests ({exc}); stopping early with what was collected.")
                break
            except Exception as exc:
                res.warn(f"@{ch}: {exc}")

        # channel 'age' estimate = date of its oldest visible post (Telegram previews show no creation date)
        active = {p_.author_id for p_ in res.posts}
        for ch in list(active)[:25]:
            try:
                page = self.fetch(ch, before="25")
                dates = [x["ts"] for x in page["posts"] if x["ts"]]
                if dates:
                    first = min(dates)
                    for post in res.posts:
                        if post.author_id == ch:
                            post.author_created_at = first
                            post.extra["created_is_estimate"] = True
            except Exception:
                break
        for post in res.posts:
            hist = cache.channel_subscriber_history(post.author_id)
            if len(hist) >= 2:
                post.extra["subscriber_change"] = hist[-1][1] - hist[0][1]
        res.leads = list(dict.fromkeys(res.leads))
        res.stats.update({"channels_checked": checked, "channels_with_hits": len(active), "posts": len(res.posts)})
        if not res.posts:
            res.warn("No matching public Telegram posts found. Try extra terms, or add a channel you know in 'Telegram seeds'.")
        return res

    def _to_post(self, raw: dict, info: dict, topic: str) -> Post:
        media = [Media(m["type"], m["url"]) for m in raw["media"]]
        return Post(
            platform="telegram", post_id=f"{raw['channel']}/{raw['id']}", url=f"https://t.me/{raw['channel']}/{raw['id']}",
            timestamp=raw["ts"], text=raw["text"], author_id=raw["channel"], author_handle=raw["channel"],
            author_name=info.get("title", ""), author_followers=info.get("subscribers"), author_avatar_url=info.get("avatar", ""),
            kind="forward" if raw["forwarded"] else "post", likes=raw["reactions"], views=raw["views"],
            engagement_approx=raw["approx"], media=media, hashtags=extract_hashtags(raw["text"]),
            mentions=extract_mentions(raw["text"]), urls=[l_ for l_ in raw["links"] if l_.startswith("http")],
            forwarded_from=raw["forwarded"], reply_to=raw["reply"], source_query=topic,
            extra=dict({"signature": raw["signature"]} if raw["signature"] else {},
                       **({"verified_type": "telegram"} if info.get("verified") else {})),
        )

    def _interactions(self, post: Post, raw: dict) -> list[Interaction]:
        out = []
        if raw["forwarded"]:
            src = telegram_links(raw["forwarded"])
            dst = f"telegram:{src[0][0]}" if src else f"telegram:{raw['forwarded'][:40].lower()}"
            out.append(Interaction("telegram", post.account_key, dst, "forward", post.post_id, post.timestamp))
        for m in post.mentions:
            out.append(Interaction("telegram", post.account_key, f"telegram:{m}", "mention", post.post_id, post.timestamp))
        return out

    def _snowball(self, raw: dict) -> list[tuple[str, str]]:
        out = []
        for name, _ in telegram_links(raw["forwarded"]):
            out.append((name, "forwarded-from"))
        for name, _ in telegram_links(" ".join(raw["links"]) + " " + raw["text"]):
            out.append((name, "linked in post"))
        for m in extract_mentions(raw["text"]):
            out.append((m, "@mention"))
        return out


class _NoPreview(Exception):
    pass