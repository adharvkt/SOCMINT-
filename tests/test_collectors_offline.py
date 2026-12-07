"""Collector logic tested offline (network calls replaced by saved pages / fake API answers)."""
from datetime import datetime, timezone
from pathlib import Path

from collectors import discovery
from collectors.base import CollectParams
from collectors.telegram_web import TelegramCollector, parse_channel_page
from collectors.youtube import YouTubeCollector
from core.config import Settings

FIX = Path(__file__).parent / "fixtures"
P = CollectParams(topic="Acme Bank", start=datetime(2026, 11, 1, tzinfo=timezone.utc), end=datetime(2026, 11, 8, tzinfo=timezone.utc))


def test_telegram_collect(monkeypatch):
    html = (FIX / "tg_channel.html").read_text(encoding="utf-8")
    monkeypatch.setattr(discovery, "discover", lambda *a, **k: ({"acme_leaks_now": "search engine"}, []))
    tc = TelegramCollector(Settings(telegram_max_channels=5, telegram_snowball_hops=1))
    calls = []

    def fake_fetch(ch, q=None, before=None):
        calls.append((ch, q, before))
        if ch == "acme_leaks_now" and before is None:
            return parse_channel_page(html, ch)
        return {"info": {"has_preview": ch == "acme_leaks_now", "title": ""}, "posts": []}

    monkeypatch.setattr(tc, "fetch", fake_fetch)
    monkeypatch.setattr(tc, "_dns", lambda: (True, "system DNS"))
    res = tc.collect(P)
    assert {p.post_id for p in res.posts} == {"acme_leaks_now/101", "acme_leaks_now/102"}
    assert any(i.type == "forward" and i.dst == "telegram:money_alerts_in" for i in res.interactions)
    assert res.leads and "t.me/+" in res.leads[0]
    snowballed = {c[0] for c in calls}
    assert {"money_alerts_in", "bank_watch_live"} <= snowballed  # followed forwards / links / mentions


def test_youtube_collect(monkeypatch):
    yt = YouTubeCollector(Settings(youtube_api_key="k", youtube_daily_unit_budget=10**9))

    def fake_call(endpoint, params, cache_ttl=None):
        if endpoint == "search":
            return {"items": [{"id": {"videoId": "AcmeVid0001"}}]}
        if endpoint == "videos":
            return {"items": [{"id": "AcmeVid0001", "snippet": {"publishedAt": "2026-11-02T12:00:00Z", "channelId": "UC1",
                    "title": "Acme Bank collapse explained", "description": "see https://t.me/acme_leaks_now/101", "channelTitle": "Money Talk",
                    "thumbnails": {"high": {"url": "https://i.ytimg.com/x.jpg"}}, "tags": ["acme bank"]},
                    "statistics": {"viewCount": "48000", "likeCount": "900", "commentCount": "2"}, "contentDetails": {}}]}
        if endpoint == "channels":
            return {"items": [{"id": "UC1", "snippet": {"publishedAt": "2026-09-28T00:00:00Z", "customUrl": "@moneytalk",
                    "thumbnails": {"default": {"url": "https://yt3.ggpht.com/a.jpg"}}}, "statistics": {"subscriberCount": "12000"}}]}
        return {}

    monkeypatch.setattr(yt, "_call", fake_call)
    res = yt.collect(P)
    vids = [p for p in res.posts if p.kind == "video"]
    assert len(vids) == 1 and vids[0].views == 48000 and vids[0].author_created_at.year == 2026
    assert "https://t.me/acme_leaks_now/101" in vids[0].urls
    assert not any(p.kind == "comment" for p in res.posts)  # comments are not collected
