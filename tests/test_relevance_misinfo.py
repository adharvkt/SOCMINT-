from datetime import datetime, timezone

from analysis import misinfo, relevance
from core.schema import Post

T = datetime(2026, 12, 5, 6, tzinfo=timezone.utc)


def P(text, pid, tags=()):
    return Post("youtube", pid, f"https://youtu.be/{pid}", T, text, "UC1", "@ch", hashtags=list(tags))


def test_relevance_filter_drops_noise():
    posts = [
        P("Thanks", "a"), P("Okgood ❤️❤️❤️", "b"), P("🔥🔥🔥 !!!", "c"), P("မင်္ဂလာပါ", "d"),
        P("Russia is helping Iran in a big way #trump #news", "e"),                       # off-topic
        P("Strait of Hormuz security: navy escort for tankers after drone attack", "f"),  # on-topic by word 'hormuz'
        P("Tanker update tonight", "g", tags=["hormuzsecurity"]),                         # on-topic by hashtag
    ]
    kept, info = relevance.filter_posts(posts, "#HormuzSecurity", [], model_name="none")
    assert {p.post_id for p in kept} == {"f", "g"}
    assert info["dropped"]["too short / emoji only"] == 4
    assert info["dropped"]["not about the topic"] == 1


def test_reverse_search_links():
    assert "TinEye" in misinfo.reverse_search_links("https://pbs.twimg.com/media/x.jpg")
    assert misinfo.reverse_search_links("local/file.jpg") == {}
