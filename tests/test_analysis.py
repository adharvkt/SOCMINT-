from core.config import load_settings
from tests.fake_case import run_fake_case as run_demo


def test_demo_end_to_end():
    res = run_demo(load_settings())
    groups = res["coordination"]["groups"]
    coordinated = [g for g in groups if g["status"] == "coordinated"]
    # the 15-account X bot network is found, with several different reasons
    bot = max(coordinated, key=lambda g: g["platforms"].get("x", 0))
    assert bot["platforms"]["x"] >= 12
    assert {"same_text", "co_posting", "created_together", "same_avatar"} <= set(bot["signals"])
    assert all(r for r in bot["reasons"])
    # news outlets with the same wire text hours apart are NOT called coordinated
    news = {"dailyledger_news", "metro_business_desk", "southfinancewire"}
    for g in coordinated:
        assert not news & {a["handle"] for a in g["accounts"]}
    # the collapse rumour starts on Telegram and spreads to X then YouTube
    o = res["origins"][0]
    assert o["earliest_observed"]["platform"] == "telegram"
    assert o["earliest_observed"]["account"] == "acme_leaks_now"
    assert [s["platform"] for s in o["platform_path"]] == ["telegram", "x", "youtube"]
    # exports exist
    from pathlib import Path

    d = Path(res["meta"]["run_dir"])
    for f in ("posts.csv", "posts.json", "narratives.json", "coordination_groups.json", "origins.json", "report.html", "run.json"):
        assert (d / f).exists() and (d / f).stat().st_size > 0
