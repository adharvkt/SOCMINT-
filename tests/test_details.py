from datetime import datetime, timedelta, timezone

from analysis import details
from core.schema import Post

T = datetime(2026, 11, 4, 9, tzinfo=timezone.utc)


def P(text, i, handle="user", name=""):
    return Post("x", str(i), f"https://x.com/{handle}/status/{i}", T + timedelta(minutes=i), text, str(i), handle, name or handle)


def test_conflicting_figures():
    posts = [P("Rs 50 crore looted from the bank", i) for i in range(3)] + [P("₹500 crore stolen!!", 10 + i) for i in range(2)]
    d = details.narrative_details(posts)
    assert d["conflicts"] and "₹50 crore" in d["conflicts"][0] and "₹500 crore" in d["conflicts"][0]
    assert details.ahead_of_sources(T, [{"kind": "reliable news", "date": "2026-11-05"}]).startswith("The first posts appeared")
