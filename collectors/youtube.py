"""YouTube collector.

Main path: official YouTube Data API v3 (free key, quota-metered, cached).
Fallback:  yt-dlp search (no quota, no date filter -> filtered locally) when
           there is no key or the daily quota is used up.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from core import cache
from core.config import Settings
from core.schema import Media, Post, parse_dt
from core.stealth import HttpClient
from core.textutil import extract_hashtags, extract_urls, matches_topic, topic_terms

from .base import CollectParams, CollectResult, Progress, noop_progress

log = logging.getLogger(__name__)
API = "https://www.googleapis.com/youtube/v3"
COST = {"search": 100, "videos": 1, "channels": 1, "commentThreads": 1}


class QuotaExhausted(Exception):
    pass


class YouTubeCollector:
    platform = "youtube"

    def __init__(self, settings: Settings):
        self.s = settings
        self.http = HttpClient(min_delay=0.3, proxy=settings.proxy)
        self.units_this_run = 0

    # ------------------------------------------------------------------ health
    def health(self) -> tuple[bool, str]:
        if not self.s.youtube_api_key:
            return False, "No YOUTUBE_API_KEY - yt-dlp fallback will be used (no date filter, slower)."
        try:
            code, data = self.http.get_json(f"{API}/videos", {"part": "id", "id": "dQw4w9WgXcQ", "key": self.s.youtube_api_key})
            cache.quota_add(1)
            if code == 200:
                return True, f"API key works. Quota used today: {cache.quota_used()} / {self.s.youtube_daily_unit_budget} units (resets midnight Pacific)."
            reason = (data.get("error", {}).get("errors") or [{}])[0].get("reason", code)
            return False, f"API key problem: {reason}"
        except Exception as exc:
            return False, f"API not reachable: {exc}"

    # ------------------------------------------------------------------ api call with cache + quota
    def _call(self, endpoint: str, params: dict, cache_ttl: float | None = 6 * 3600) -> dict:
        key = f"yt:{endpoint}:{sorted(params.items())}"
        if cache_ttl:
            hit = cache.cache_get(key, max_age=cache_ttl)
            if hit is not None:
                return hit
        cost = COST.get(endpoint, 1)
        if cache.quota_used() + cost > self.s.youtube_daily_unit_budget:
            raise QuotaExhausted("Daily YouTube quota budget reached")
        code, data = self.http.get_json(f"{API}/{endpoint}", {**params, "key": self.s.youtube_api_key})
        cache.quota_add(cost)
        self.units_this_run += cost
        if code == 403:
            reason = (data.get("error", {}).get("errors") or [{}])[0].get("reason", "")
            if "quota" in reason.lower() or "limit" in reason.lower():
                raise QuotaExhausted(reason)
            if reason == "commentsDisabled":
                return {}
            raise RuntimeError(f"YouTube API 403: {reason}")
        if code != 200:
            raise RuntimeError(f"YouTube API {code}: {str(data)[:200]}")
        if cache_ttl:
            cache.cache_set(key, data)
        return data

    # ------------------------------------------------------------------ collect
    def collect(self, p: CollectParams, progress: Progress = noop_progress) -> CollectResult:
        res = CollectResult(platform=self.platform)
        if not self.s.youtube_api_key:
            res.method = "yt-dlp"
            res.warn("No YouTube API key: using yt-dlp fallback (fewer details, no account creation dates).")
            return self._collect_ytdlp(p, res, progress)
        res.method = "YouTube Data API v3"
        terms = topic_terms(p.topic, p.extra_terms)
        query = " | ".join(dict.fromkeys(t.lstrip("#") for t in terms[:3]))  # OR query, saves quota
        video_ids: list[str] = []
        try:
            for win_start, win_end in _windows(p.start, p.end):
                progress(f"YouTube: searching {win_start:%d %b %H:%M} - {win_end:%d %b %H:%M}", 0.1)
                for order in ("date", "relevance"):
                    token = None
                    for _ in range(4 if p.cap != float("inf") else 10):  # 200 (or 500 with no limit) per window/order
                        params = {"part": "snippet", "q": query, "type": "video", "order": order, "maxResults": 50,
                                  "publishedAfter": _rfc(win_start), "publishedBefore": _rfc(win_end)}
                        if token:
                            params["pageToken"] = token
                        data = self._call("search", params, cache_ttl=6 * 3600)
                        for it in data.get("items", []):
                            vid = it.get("id", {}).get("videoId")
                            if vid and vid not in video_ids:
                                video_ids.append(vid)
                        token = data.get("nextPageToken")
                        if not token or len(video_ids) >= p.cap:
                            break
                    if len(video_ids) >= p.cap:
                        break
                if len(video_ids) >= p.cap:
                    break
        except QuotaExhausted as exc:
            res.warn(f"YouTube quota reached ({exc}). Results are partial; quota resets at midnight Pacific time.")
        except Exception as exc:
            res.warn(f"YouTube search error: {exc}")
        if not video_ids:
            if res.warnings and any("quota" in w.lower() for w in res.warnings):
                res.warn("Trying yt-dlp fallback because the API quota is used up.")
                return self._collect_ytdlp(p, res, progress)
            res.stats["videos"] = 0
            return res

        progress(f"YouTube: fetching details for {len(video_ids)} videos", 0.4)
        videos = self._videos(video_ids if p.cap == float("inf") else video_ids[: int(p.cap)], res)
        channel_ids = {v["snippet"]["channelId"] for v in videos}
        channels = self._channels(channel_ids, res)
        for v in videos:
            post = self._video_to_post(v, channels.get(v["snippet"]["channelId"], {}), p.topic)
            if post and p.start <= post.timestamp < p.end:
                res.posts.append(post)

        if p.include_transcripts:
            progress("YouTube: reading captions of top videos", 0.55)
            self._add_transcripts(res.posts[:30], res)

        relevant = [x for x in res.posts if matches_topic(x.text, terms)]
        res.stats["videos"] = len(res.posts)
        res.stats["videos_matching_text"] = len(relevant)
        res.stats["quota_units_this_run"] = self.units_this_run
        res.stats["quota_used_today"] = cache.quota_used()
        return res

    # ------------------------------------------------------------------ details
    def _videos(self, ids: list[str], res: CollectResult) -> list[dict]:
        out = []
        for i in range(0, len(ids), 50):
            try:
                data = self._call("videos", {"part": "snippet,statistics,contentDetails", "id": ",".join(ids[i:i + 50])})
                out.extend(data.get("items", []))
            except QuotaExhausted:
                res.warn("Quota ended while reading video details.")
                break
        return out

    def _channels(self, ids: set[str], res: CollectResult) -> dict[str, dict]:
        ids_l, out = list(ids), {}
        for i in range(0, len(ids_l), 50):
            try:
                data = self._call("channels", {"part": "snippet,statistics", "id": ",".join(ids_l[i:i + 50])}, cache_ttl=7 * 86400)
                for c in data.get("items", []):
                    out[c["id"]] = c
            except QuotaExhausted:
                res.warn("Quota ended while reading channel details (creation dates missing for some).")
                break
        return out

    def _video_to_post(self, v: dict, ch: dict, topic: str) -> Post | None:
        sn, st = v.get("snippet", {}), v.get("statistics", {})
        ts = parse_dt(sn.get("publishedAt"))
        if not ts:
            return None
        thumbs = sn.get("thumbnails", {})
        thumb = (thumbs.get("high") or thumbs.get("medium") or thumbs.get("default") or {}).get("url", "")
        text = f"{sn.get('title', '')}\n{sn.get('description', '')}".strip()
        csn, cst = ch.get("snippet", {}), ch.get("statistics", {})
        vid = v["id"]
        return Post(
            platform="youtube", post_id=vid, url=f"https://www.youtube.com/watch?v={vid}", timestamp=ts,
            text=text, author_id=sn.get("channelId", ""), author_handle=csn.get("customUrl", "") or sn.get("channelTitle", ""),
            author_name=sn.get("channelTitle", ""), author_created_at=parse_dt(csn.get("publishedAt")),
            author_followers=_int(cst.get("subscriberCount")),
            author_avatar_url=(csn.get("thumbnails", {}).get("default", {}) or {}).get("url", ""),
            kind="video", lang=sn.get("defaultAudioLanguage") or sn.get("defaultLanguage") or "",
            likes=_int(st.get("likeCount")), replies=_int(st.get("commentCount")), views=_int(st.get("viewCount")),
            media=[Media("thumbnail", thumb), Media("video", f"https://www.youtube.com/watch?v={vid}")] if thumb else [],
            hashtags=list(dict.fromkeys([t.lower() for t in sn.get("tags", [])[:15]] + extract_hashtags(text))),
            urls=extract_urls(sn.get("description", "")), source_query=topic,
            extra={"duration": v.get("contentDetails", {}).get("duration", ""), "title": sn.get("title", "")},
        )

    def _add_transcripts(self, posts: list[Post], res: CollectResult) -> None:
        try:
            from youtube_transcript_api import YouTubeTranscriptApi  # type: ignore
        except Exception:
            res.warn("youtube-transcript-api not installed: spoken words not analysed.")
            return
        done = 0
        for post in posts:
            text = ""
            try:
                try:  # v1.x API
                    fetched = YouTubeTranscriptApi().fetch(post.post_id, languages=["ml", "en", "hi", "ta"])
                    text = " ".join(s.text for s in fetched)
                except AttributeError:  # older API
                    segs = YouTubeTranscriptApi.get_transcript(post.post_id, languages=["ml", "en", "hi", "ta"])
                    text = " ".join(s["text"] for s in segs)
            except Exception:
                continue
            if text:
                post.extra["transcript"] = text[:20000]
                post.text = f"{post.text}\n[transcript] {text[:3000]}"
                done += 1
        res.stats["transcripts"] = done

    # ------------------------------------------------------------------ fallback
    def _collect_ytdlp(self, p: CollectParams, res: CollectResult, progress: Progress) -> CollectResult:
        try:
            import yt_dlp  # type: ignore
        except Exception:
            res.status = "failed"
            res.warn("yt-dlp is not installed and there is no API key - YouTube skipped.")
            return res
        progress("YouTube (yt-dlp): searching newest videos", 0.2)
        n = 200 if p.cap == float("inf") else int(min(p.cap, 200))
        opts = {"quiet": True, "skip_download": True, "extract_flat": True, "noplaylist": True}
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(f"ytsearchdate{n}:{p.topic.lstrip('#')}", download=False)
            entries = [e for e in (info or {}).get("entries", []) if e]
        except Exception as exc:
            res.status = "failed"
            res.warn(f"yt-dlp search failed: {exc}")
            return res
        detail_opts = {"quiet": True, "skip_download": True, "noplaylist": True}
        with yt_dlp.YoutubeDL(detail_opts) as ydl:
            for i, e in enumerate(entries[:60]):
                progress(f"YouTube (yt-dlp): video {i + 1}/{min(len(entries), 60)}", 0.2 + 0.6 * i / max(1, len(entries)))
                try:
                    d = ydl.extract_info(f"https://www.youtube.com/watch?v={e['id']}", download=False)
                except Exception:
                    continue
                ts = parse_dt(d.get("timestamp")) or (datetime.strptime(d["upload_date"], "%Y%m%d").replace(tzinfo=timezone.utc) if d.get("upload_date") else None)
                if not ts or not (p.start <= ts < p.end):
                    continue
                text = f"{d.get('title', '')}\n{d.get('description', '')}"
                res.posts.append(Post(
                    platform="youtube", post_id=d["id"], url=d.get("webpage_url", ""), timestamp=ts, text=text,
                    author_id=d.get("channel_id", ""), author_handle=d.get("uploader_id", "") or d.get("channel", ""),
                    author_name=d.get("channel", ""), author_followers=d.get("channel_follower_count"),
                    kind="video", likes=d.get("like_count"), replies=d.get("comment_count"), views=d.get("view_count"),
                    media=[Media("thumbnail", d.get("thumbnail", "")), Media("video", d.get("webpage_url", ""))],
                    hashtags=[t.lower() for t in (d.get("tags") or [])[:15]], urls=extract_urls(d.get("description", "")),
                    source_query=p.topic,
                ))
        res.stats["videos"] = len(res.posts)
        return res


def _windows(start: datetime, end: datetime):
    """Split long ranges into daily windows (YouTube search stops after a few hundred results)."""
    span = end - start
    if span <= timedelta(days=1):
        yield start, end
        return
    step = timedelta(days=1) if span <= timedelta(days=14) else timedelta(days=max(1, span.days // 14))
    cur = start
    while cur < end:
        nxt = min(end, cur + step)
        yield cur, nxt
        cur = nxt


def _rfc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _int(v) -> int | None:
    try:
        return int(v)
    except (TypeError, ValueError):
        return None
