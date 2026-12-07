"""FAKE test data (fictional brand "Acme Bank") used only by the automatic tests. Not part of the app.

It contains: a bot network on X (new accounts, same avatar, same text within
minutes, retweeting each other), a Telegram channel that starts the rumour and
is forwarded by other channels, a YouTube video that links the Telegram post,
organic complaints, and news syndication that should NOT be flagged.
Every name, account and post here is invented.
"""
from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image, ImageDraw

from core.schema import Interaction, Media, Post

OUT = Path(__file__).parent / "fixtures" / "fake_media"
T0 = datetime(2026, 11, 2, 8, 0, tzinfo=timezone.utc)


def _img(path: Path, seed: int, noise: int = 0) -> str:
    if path.exists():
        return str(path)
    r = random.Random(seed)
    im = Image.new("RGB", (200, 200), tuple(r.randint(30, 220) for _ in range(3)))
    d = ImageDraw.Draw(im)
    for _ in range(9):
        x, y = r.randint(0, 160), r.randint(0, 160)
        d.ellipse([x, y, x + r.randint(20, 90), y + r.randint(20, 90)], fill=tuple(r.randint(0, 255) for _ in range(3)))
    if noise:
        nr = random.Random(seed * 100 + noise)
        for _ in range(40):
            d.point((nr.randint(0, 199), nr.randint(0, 199)), fill=(255, 255, 255))
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path)
    return str(path)


def build() -> tuple[list[Post], list[Interaction]]:
    r = random.Random(7)
    posts: list[Post] = []
    inter: list[Interaction] = []
    bot_avatar = [_img(OUT / f"bot_av_{i}.png", seed=999, noise=i) for i in range(5)]
    meme = _img(OUT / "meme_collapse.png", seed=4242)

    # ---------------- Telegram origin + forwarding channels
    origin_text = ("BREAKING: Acme Bank is about to collapse. Insiders say withdrawals will be frozen on Monday. "
                   "Take your money out NOW before it is too late! #AcmeBankCollapse")
    posts.append(Post("telegram", "acme_leaks_now/101", "https://t.me/acme_leaks_now/101", T0, origin_text, "acme_leaks_now",
                      "acme_leaks_now", "Acme Leaks", datetime(2026, 10, 20, tzinfo=timezone.utc), 1800, _img(OUT / "tg_leaks.png", 11),
                      views=5400, likes=320, engagement_approx=True, media=[Media("photo", meme)], hashtags=["acmebankcollapse"],
                      extra={"created_is_estimate": True}))
    for i, ch in enumerate(["money_alerts_in", "kerala_finance_news", "bank_watch_live", "crypto_vs_banks"]):
        ts = T0 + timedelta(minutes=6 + i * 3)
        p = Post("telegram", f"{ch}/{500 + i}", f"https://t.me/{ch}/{500 + i}", ts, origin_text, ch, ch, ch.replace("_", " ").title(),
                 datetime(2026, 10, 18 + i, tzinfo=timezone.utc), 900 + i * 300, _img(OUT / f"tg_{ch}.png", 20 + i), kind="forward",
                 views=1200 + i * 400, forwarded_from="https://t.me/acme_leaks_now/101", media=[Media("photo", meme)],
                 extra={"created_is_estimate": True})
        posts.append(p)
        inter.append(Interaction("telegram", p.account_key, "telegram:acme_leaks_now", "forward", p.post_id, ts))
    ml_text = "Acme Bank പൊളിയാൻ പോകുന്നു! തിങ്കളാഴ്ച മുതൽ പണം പിൻവലിക്കാൻ പറ്റില്ല. ഉടൻ പണം എടുക്കൂ #AcmeBankCollapse"
    posts.append(Post("telegram", "malayali_money/77", "https://t.me/malayali_money/77", T0 + timedelta(minutes=35), ml_text,
                      "malayali_money", "malayali_money", "Malayali Money", datetime(2026, 10, 22, tzinfo=timezone.utc), 2500,
                      _img(OUT / "tg_mm.png", 31), views=3100, extra={"created_is_estimate": True}))

    # ---------------- X bot network (created 1-7 Oct 2026, same avatar for 5, same text in bursts, retweet each other)
    bots = [f"truth_saver_{n}" for n in (11, 27, 38, 42, 56, 63, 71, 84, 90, 102, 118, 125, 131, 147, 152)]
    templates = [
        "Acme Bank is about to collapse. Withdrawals frozen on Monday. Take your money out NOW! #AcmeBankCollapse t.me/acme_leaks_now/101",
        "Acme Bank is about to collapse!! Withdrawals frozen Monday. Take your money out now #AcmeBankCollapse t.me/acme_leaks_now/101",
        "acme bankil ninnu panam ippo thanne edukku, bank pottan pokunnu. monday muthal withdrawal illa #AcmeBankCollapse",
    ]
    for bi, b in enumerate(bots):
        created = datetime(2026, 10, 1, tzinfo=timezone.utc) + timedelta(days=bi % 7, hours=r.randint(0, 20))
        av = bot_avatar[bi] if bi < 5 else _img(OUT / f"bot_u_{bi}.png", 300 + bi)
        for burst in range(3):
            ts = T0 + timedelta(minutes=40 + burst * 180 + r.randint(0, 3), seconds=r.randint(0, 59))
            txt = templates[(bi + burst) % len(templates)]
            pid = f"19{bi:02d}{burst}000{r.randint(100, 999)}"
            posts.append(Post("x", pid, f"https://x.com/{b}/status/{pid}", ts, txt, f"88{bi:03d}", b, b.replace("_", " ").title(),
                              created, r.randint(3, 40), av, likes=r.randint(0, 12), shares=r.randint(0, 30), replies=r.randint(0, 3),
                              views=r.randint(80, 900), media=[Media("photo", meme)] if burst == 0 else [],
                              hashtags=["acmebankcollapse"], urls=["https://t.me/acme_leaks_now/101"] if "t.me" in txt else []))
        for other in r.sample(range(len(bots)), 5):
            if other != bi:
                inter.append(Interaction("x", f"x:88{bi:03d}", f"x:88{other:03d}", "retweet", "", T0 + timedelta(hours=1)))

    # ---------------- YouTube video that amplifies the rumour
    vts = T0 + timedelta(hours=4)
    posts.append(Post("youtube", "AcmeVid0001", "https://www.youtube.com/watch?v=AcmeVid0001", vts,
                      "Acme Bank COLLAPSE explained - withdraw your money before Monday?\nSource: https://t.me/acme_leaks_now/101",
                      "UCfakeChannelMoneyTalk", "@moneytalk_daily", "Money Talk Daily", datetime(2026, 9, 28, tzinfo=timezone.utc), 12000,
                      _img(OUT / "yt_mt.png", 41), kind="video", likes=900, replies=210, views=48000,
                      media=[Media("thumbnail", meme), Media("video", "https://www.youtube.com/watch?v=AcmeVid0001")],
                      urls=["https://t.me/acme_leaks_now/101"]))
    # ---------------- X posts linking the YouTube video
    for i, b in enumerate(bots[:6]):
        ts = vts + timedelta(minutes=30 + i, seconds=r.randint(0, 40))
        pid = f"2900{i}{r.randint(1000, 9999)}"
        posts.append(Post("x", pid, f"https://x.com/{b}/status/{pid}", ts,
                          "Watch this before Monday!! Acme Bank collapse explained https://www.youtube.com/watch?v=AcmeVid0001",
                          f"88{i:03d}", b, b, datetime(2026, 10, 1, tzinfo=timezone.utc) + timedelta(days=i % 7), r.randint(3, 40),
                          bot_avatar[i] if i < 5 else "", urls=["https://www.youtube.com/watch?v=AcmeVid0001"], likes=r.randint(0, 9)))

    # ---------------- second rumour (CEO), small and mixed
    ceo = ["Hearing that the Acme Bank CEO was detained by investigators this morning?? anyone confirm",
           "Acme Bank CEO arrested? that's what a friend in the branch said, no news yet",
           "Is the Acme Bank CEO really arrested or is this another fake forward",
           "Acme Bank CEO arrest rumour spreading on WhatsApp, can't find any source"]
    for i in range(14):
        ts = T0 + timedelta(days=1, hours=r.randint(0, 30), minutes=r.randint(0, 59))
        h = f"user_{r.randint(1000, 9999)}"
        pid = f"31{i:03d}{r.randint(1000, 9999)}"
        posts.append(Post("x", pid, f"https://x.com/{h}/status/{pid}", ts, ceo[i % 4] + ("" if i < 4 else f" ({i})"), f"77{i:04d}", h, h,
                          datetime(2014 + i % 9, r.randint(1, 12), 5, tzinfo=timezone.utc), r.randint(50, 3000),
                          _img(OUT / f"org_ceo_{i}.png", 700 + i), likes=r.randint(0, 40), shares=r.randint(0, 6)))

    # ---------------- organic customer complaints
    comp = ["Acme Bank app has been down since morning, cannot even check my balance",
            "ATM at MG Road not dispensing cash, Acme Bank please fix this",
            "Acme Bank customer care kept me on hold for 40 minutes, terrible service",
            "acme bank app login OTP not coming for 2 days now",
            "Acme Bank UPI payments failing again today, third time this week",
            "Transferred money via Acme Bank netbanking, still pending after 6 hours"]
    for i in range(45):
        ts = T0 + timedelta(hours=r.randint(-20, 120), minutes=r.randint(0, 59))
        plat = "x"
        h = f"cust{i}_{r.randint(10, 99)}"
        txt = comp[i % len(comp)] + r.choice(["", " 😡", " #AcmeBank", " pls help", " seriously?"]) + f" {r.choice(['', 'day ' + str(i % 5)])}"
        pid = f"41{i:03d}{r.randint(1000, 9999)}"
        url = f"https://x.com/{h}/status/{pid}" if plat == "x" else f"https://www.youtube.com/watch?v=AcmeVid0001&lc=o{i}"
        posts.append(Post(plat, pid, url, ts, txt, f"66{i:04d}" if plat == "x" else f"UCorganic{i:04d}", h, h,
                          datetime(2012 + i % 12, 1 + i % 12, 10, tzinfo=timezone.utc), r.randint(20, 5000),
                          _img(OUT / f"org_{i}.png", 900 + i), kind="post" if plat == "x" else "comment",
                          likes=r.randint(0, 80), shares=r.randint(0, 10), replies=r.randint(0, 15)))

    # ---------------- news syndication (same text, but hours apart and old verified accounts -> should NOT be 'coordinated')
    news = "Acme Bank says all customer deposits are safe and insured; regulator confirms no restrictions on withdrawals"
    for i, h in enumerate(["dailyledger_news", "metro_business_desk", "southfinancewire"]):
        ts = T0 + timedelta(days=2, hours=i * 3)
        pid = f"51{i}0000{i}"
        posts.append(Post("x", pid, f"https://x.com/{h}/status/{pid}", ts, news + f" - {h.split('_')[0].title()} report", f"55{i:04d}", h,
                          h.replace("_", " ").title(), datetime(2010 + i, 3, 1, tzinfo=timezone.utc), 250000 + i * 40000,
                          _img(OUT / f"news_{i}.png", 1200 + i), likes=900, shares=300, replies=120, views=90000))
    # ---------------- breaking event: robbery with conflicting figures before official information
    amounts = ["₹50 crore"] * 6 + ["₹500 crore"] * 4 + ["₹5 crore"] * 3
    rob_t0 = datetime(2026, 11, 4, 9, 10, tzinfo=timezone.utc)
    for i, amt in enumerate(amounts):
        plat = "telegram" if i % 4 == 0 else "x"
        ts = rob_t0 + timedelta(minutes=7 * i + r.randint(0, 5))
        h = f"citywatch{i}" if plat == "x" else f"breaking_city_{i}"
        txt = r.choice([f"Armed robbery at Acme Bank Kochi branch, {amt} looted!", f"BREAKING: robbers took {amt} from Acme Bank vault",
                        f"Acme Bank robbery: {amt} stolen this morning, police on the spot"])
        pid = f"61{i:03d}{r.randint(1000, 9999)}"
        url = f"https://x.com/{h}/status/{pid}" if plat == "x" else f"https://t.me/{h}/{pid}"
        posts.append(Post(plat, pid if plat == "x" else f"{h}/{pid}", url, ts, txt, f"44{i:04d}" if plat == "x" else h, h, h,
                          datetime(2015 + i % 8, 5, 1, tzinfo=timezone.utc), r.randint(100, 9000), _img(OUT / f"rob_{i}.png", 1500 + i),
                          likes=r.randint(5, 300), shares=r.randint(1, 120), views=r.randint(500, 40000)))
    posts.append(Post("x", "7100001", "https://x.com/dailyledger_news/status/7100001", datetime(2026, 11, 5, 6, tzinfo=timezone.utc),
                      "Police: ₹1.2 crore stolen in Acme Bank Kochi branch robbery; figures circulating online are wrong",
                      "550000", "dailyledger_news", "Daily Ledger News", datetime(2010, 3, 1, tzinfo=timezone.utc), 250000,
                      _img(OUT / "news_0.png", 1200), likes=2100, shares=800, views=310000))

    # ---------------- deepfake-style scam: fake CEO video promoting an "investment app" (all fictional)
    reel = _img(OUT / "fake_ceo_reel.png", 777)
    for i, h in enumerate(["AcmeBank_Official_Help", "acmebank_invest", "AcmeBankRewards", "acme_bank_care24"]):
        ts = datetime(2026, 11, 6, 15, 0, tzinfo=timezone.utc) + timedelta(minutes=i * 2)
        pid = f"81{i:03d}{r.randint(1000, 9999)}"
        posts.append(Post("x", pid, f"https://x.com/{h}/status/{pid}", ts,
                          "Acme Bank CEO Raghav Menon announces Acme Invest app: invest ₹21,000 and earn ₹50,000 daily! "
                          "Guaranteed returns, limited slots - register now on WhatsApp wa.me/919000000000",
                          f"33{i:04d}", h, "Acme Bank Official", datetime(2026, 10, 28 + i % 3, tzinfo=timezone.utc), r.randint(2, 30),
                          bot_avatar[0], likes=r.randint(10, 60), shares=r.randint(5, 40), views=r.randint(2000, 9000),
                          media=[Media("thumbnail", reel), Media("video", f"https://example.org/demo/reel_{i}.mp4")],
                          urls=["https://wa.me/919000000000"]))
    return posts, inter


def _demo_evidence(claim: str, query: str, fc_key: str, since):
    """Offline, invented evidence so the demo shows how claim checking looks (all names are fictional)."""
    c = claim.lower()
    if "collapse" in c or "withdraw" in c or "frozen" in c or "panam" in c:
        return [{"kind": "fact-check", "title": "Viral posts claim Acme Bank will freeze withdrawals on Monday", "source": "Demo Fact Check",
                 "url": "https://example.org/fact-check/acme-bank-collapse", "date": "2026-11-03", "rating": "False"},
                {"kind": "reliable news", "title": "Acme Bank says deposits are safe, regulator confirms no withdrawal limits",
                 "source": "Demo News Agency", "url": "https://example.org/news/acme-bank-deposits-safe", "date": "2026-11-03"}], []
    if "robbery" in c or "looted" in c or "stolen" in c or "robbers" in c:
        return [{"kind": "reliable news", "title": "Police: Rs 1.2 crore stolen in Acme Bank Kochi branch robbery", "source": "Demo News Agency",
                 "url": "https://example.org/news/acme-robbery-police", "date": "2026-11-05"},
                {"kind": "reliable news", "title": "Acme Bank Kochi branch robbery: police say 1.2 crore stolen, suspects identified",
                 "source": "Demo Times", "url": "https://example.org/news/acme-robbery", "date": "2026-11-05"}], []
    if "invest" in c or "daily" in c or "whatsapp" in c:
        return [], []
    if "app" in c or "atm" in c or "upi" in c or "otp" in c:
        return [{"kind": "reliable news", "title": "Acme Bank app outage hits customers for second day", "source": "Demo Daily",
                 "url": "https://example.org/news/acme-app-outage", "date": "2026-11-02"},
                {"kind": "reliable news", "title": "Acme Bank customers report app and UPI failures", "source": "Demo Times",
                 "url": "https://example.org/news/acme-upi", "date": "2026-11-02"}], []
    return [], []


def run_fake_case(settings, progress=None) -> dict:
    from analysis import claimcheck, misinfo_check
    from pipeline import RunParams, run

    posts, inter = build()
    # an invented "official" account: its post is the evidence the robbery claims are compared with
    official = Post("x", "9001", "https://x.com/demo_city_police/status/9001", datetime(2026, 11, 5, 9, 0, tzinfo=timezone.utc),
                    "Acme Bank Kochi branch robbery: Rs 1.2 crore stolen. Two suspects identified. No customer deposits affected.",
                    "7001", "demo_city_police", "Demo City Police", datetime(2015, 1, 1, tzinfo=timezone.utc), 250000, "")
    rp = RunParams(topic="Acme Bank", start=datetime(2026, 11, 1, tzinfo=timezone.utc), end=datetime(2026, 11, 8, tzinfo=timezone.utc),
                   platforms=[], fact_check=True, use_ai=False, translate=False,
                   trusted_accounts=["x:demo_city_police"])
    real, real_feeds = claimcheck.gather_evidence, misinfo_check.fetch_feeds
    claimcheck.gather_evidence = _demo_evidence  # tests only: no internet lookups
    misinfo_check.fetch_feeds = lambda feeds, *a, **k: []
    try:
        res = run(rp, settings, progress, previous={"_posts": posts, "_interactions": inter, "meta": {}, "_official": [official]})
    finally:
        claimcheck.gather_evidence, misinfo_check.fetch_feeds = real, real_feeds
    res["meta"]["platforms"] = ["x", "youtube", "telegram"]
    res["meta"]["params"]["platforms"] = ["x", "youtube", "telegram"]
    res["collectors"] = [{"platform": p, "status": "ok", "method": "test data", "warnings": [], "stats": {},
                          "leads": [], "posts": sum(1 for x in posts if x.platform == p)} for p in ("x", "youtube", "telegram")]
    from report.exporter import save_run

    save_run(res)
    return res
