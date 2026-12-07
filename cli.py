"""Command-line use (no UI).

  python cli.py health
  python cli.py run --topic "Reliance Industries" --start 2026-11-01 --end 2026-11-07 --platforms x,youtube,telegram
  python cli.py run --topic "#RelianceIndustries" --last-hours 3
"""
from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime, timedelta, timezone

import pipeline
from core.config import load_settings


def _progress(msg: str, frac: float) -> None:
    sys.stdout.write(f"\r[{int(frac * 100):3d}%] {msg[:90]:<90}")
    sys.stdout.flush()


def _params(a) -> pipeline.RunParams:
    now = datetime.now(timezone.utc)
    if a.last_hours:
        start, end = now - timedelta(hours=a.last_hours), now
    else:
        start = datetime.fromisoformat(a.start).replace(tzinfo=timezone.utc)
        end = min(now, datetime.fromisoformat(a.end).replace(tzinfo=timezone.utc) + timedelta(days=1)) if a.end else now
    return pipeline.RunParams(topic=a.topic, start=start, end=end, platforms=a.platforms.split(","),
                              extra_terms=[t for t in (a.extra or "").split(",") if t], max_posts=a.max_posts,
                              telegram_seeds=[t for t in (a.seeds or "").split(",") if t], lookback_hours=a.lookback,
                              include_transcripts=a.transcripts)


def _summary(res: dict) -> None:
    print("\n")
    for c in res["collectors"]:
        print(f"  {c['platform']:<9} {c['status']:<8} {c['posts']:>5} posts  ({c.get('method')})")
        for w in c["warnings"]:
            print(f"      ! {w}")
    print(f"\n  Overall risk: {res.get('risk', {}).get('level')}\n  {res.get('summary', {}).get('summary', '')}")
    print(f"\n  Narratives: {len([n for n in res['narratives'] if n['id'] >= 0])}")
    for n in res["narratives"][:8]:
        print(f"    #{n['id'] + 1:<3} {n['size']:>4} posts  [{n.get('risk', {}).get('level', '-')}] {n['label']}")
    print(f"\n  Groups: {len(res['coordination']['groups'])}")
    for g in res["coordination"]["groups"][:6]:
        print(f"    Group {g['id']}: {g['status']} {g['confidence']} ({g['score']}) - {g['size']} accounts")
        for r in g["reasons"][:3]:
            print(f"       - {r[:140]}")
    print(f"\n  Saved to: {res['meta']['run_dir']}  (open report.html)\n")


def main():
    ap = argparse.ArgumentParser(description="SOCMINT coordinated activity & misinformation detector")
    ap.add_argument("cmd", choices=["run", "health"])
    ap.add_argument("--topic")
    ap.add_argument("--start", help="YYYY-MM-DD (UTC)")
    ap.add_argument("--end", help="YYYY-MM-DD (UTC, inclusive)")
    ap.add_argument("--last-hours", type=int, default=0)
    ap.add_argument("--platforms", default="x,youtube,telegram")
    ap.add_argument("--extra", help="extra terms, comma separated")
    ap.add_argument("--seeds", help="Telegram channels you know, comma separated")
    ap.add_argument("--max-posts", type=int, default=load_settings().max_posts_per_platform, help="0 = no limit")
    ap.add_argument("--lookback", type=int, default=0, help="extra hours before start, for origin checks")
    ap.add_argument("--transcripts", action="store_true")
    ap.add_argument("-v", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO if a.v else logging.WARNING)
    s = load_settings()

    if a.cmd == "health":
        from core.health import run_all

        print("Checking the keys and cookies in config.env...")
        for st, name, msg in run_all(s):
            print(f"{ {'ok': 'OK  ', 'warn': 'WARN', 'fail': 'FAIL'}[st]} {name:24} {msg}")
        return
    if not a.topic or not (a.start or a.last_hours):
        ap.error("--topic and either --start or --last-hours are required")
    res = pipeline.run(_params(a), s, _progress)
    _summary(res)


if __name__ == "__main__":
    main()
