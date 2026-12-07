from pathlib import Path

from collectors.telegram_web import INVITE_RE, parse_channel_page
from collectors.x_playwright import _iter_tweets, graphql_tweet_to_post
from collectors.x_twscrape import cookie_dict, normalize_cookies
from core.textutil import canonical_url, detect_script_lang, parse_count, telegram_links, topic_terms

FIX = Path(__file__).parent / "fixtures"


def test_telegram_page():
    page = parse_channel_page((FIX / "tg_channel.html").read_text(encoding="utf-8"), "acme_leaks_now")
    info, posts = page["info"], page["posts"]
    assert info["title"] == "Acme Leaks" and info["subscribers"] == 1800 and info["has_preview"]
    assert len(posts) == 2
    p1, p2 = posts
    assert p1["id"] == "101" and p1["views"] == 5400 and p1["approx"]
    assert p1["reactions"] == 1420
    assert p1["media"][0]["url"].endswith("photo1.jpg")
    assert "https://t.me/bank_watch_live/55" in p1["links"]
    assert INVITE_RE.findall(" ".join(p1["links"]))
    assert p2["forwarded"] == "https://t.me/money_alerts_in/9"
    assert any(m["type"] == "video" for m in p2["media"])
    assert p2["ts"].hour == 9


def test_graphql_tweet():
    user = {"rest_id": "42", "legacy": {"followers_count": 12}, "avatar": {"image_url": "https://pbs.twimg.com/a_normal.jpg"},
            "core": {"screen_name": "truth_saver_11", "name": "TS", "created_at": "Wed Oct 01 10:00:00 +0000 2026"}}
    legacy = {"full_text": "Acme Bank is about to collapse #AcmeBankCollapse", "created_at": "Mon Nov 02 08:41:00 +0000 2026",
              "favorite_count": 3, "retweet_count": 2, "quote_count": 1, "reply_count": 0, "lang": "en",
              "entities": {"hashtags": [{"text": "AcmeBankCollapse"}], "user_mentions": [{"screen_name": "x", "id_str": "7"}], "urls": []}}
    tweet = {"__typename": "Tweet", "rest_id": "1855", "core": {"user_results": {"result": user}}, "views": {"count": "345"}, "legacy": legacy}
    entry = {"content": {"itemContent": {"tweet_results": {"result": tweet}}}}
    data = {"data": {"timeline": {"instructions": [{"entries": [entry]}]}}}
    tweets = list(_iter_tweets([data]))
    assert len(tweets) == 1
    post, inter = graphql_tweet_to_post(tweets[0], "Acme Bank")
    assert post.author_handle == "truth_saver_11" and post.author_created_at.year == 2026
    assert post.shares == 3 and post.views == 345 and post.hashtags == ["acmebankcollapse"]
    assert post.author_avatar_url.endswith("a_200x200.jpg")
    assert inter[0].type == "mention"


def test_text_helpers():
    assert parse_count("1.2K") == (1200, True)
    assert parse_count("987") == (987, False)
    assert telegram_links("see t.me/s/Acme_Leaks_Now/5 and t.me/joinchat/xyz") == [("acme_leaks_now", "5")]
    assert canonical_url("https://youtu.be/AcmeVid0001?si=abc") == canonical_url("https://www.youtube.com/watch?v=AcmeVid0001&utm_source=x")
    assert detect_script_lang("Acme Bank പൊളിയാൻ പോകുന്നു പണം") == "ml"
    assert detect_script_lang("acme bankil ninnu panam ippo thanne edukku") == "ml-Latn"
    assert "acme bank collapse" in topic_terms("#AcmeBankCollapse")


def test_cookies():
    from collectors.x_twscrape import check_cookies

    tok, ct0 = "0123456789abcdef0123456789abcdef01234567", "abcdef0123456789abcdef0123456789"
    assert cookie_dict(f"auth_token={tok}; ct0={ct0}") == {"auth_token": tok, "ct0": ct0}
    assert normalize_cookies(f'[{{"name":"auth_token","value":"{tok}"}},{{"name":"ct0","value":"{ct0}"}}]') == f"auth_token={tok}; ct0={ct0}"
    # a full browser cookie line with junk (and a cut g_state value) is cleaned to the two needed cookies
    clean, probs = check_cookies(f"guest_id=v1%3A17; auth_token={tok}; ct0={ct0}; g_state={{'i_l':0\u2026")
    assert clean == f"auth_token={tok}; ct0={ct0}" and not probs
    # a value cut with the ellipsis character is reported
    assert check_cookies(f"auth_token={tok[:20]}\u2026; ct0={ct0}")[1]
