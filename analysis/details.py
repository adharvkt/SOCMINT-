"""Details check for breaking events.

When something happens (a bank robbery, an attack, a crash), numbers spread long before
official information: "Rs 50 crore stolen", "Rs 500 crore stolen", "12 dead", "120 dead".
This module pulls those figures out of every post, groups them by kind, and flags:
  - conflicting versions (posts give different amounts / counts for the same thing)
  - figures that appeared before any reliable outlet reported the event
It never judges the language; it compares the specific facts people claim.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import datetime

from core.schema import Post

_NUM = r"(\d{1,3}(?:[,\s]\d{2,3})+|\d+(?:\.\d+)?)"
MONEY_RES = [
    (re.compile(rf"(?:₹|rs\.?|inr|rupees?)\s*{_NUM}\s*(crore|cr|lakh|lac|lakhs|million|mn|billion|bn|thousand|k)?", re.I), "INR"),
    (re.compile(rf"{_NUM}\s*(crore|cr|lakh|lac|lakhs)\s*(?:rupees|rs|₹)?", re.I), "INR"),
    (re.compile(rf"(?:\$|usd|us\$)\s*{_NUM}\s*(million|mn|billion|bn|thousand|k)?", re.I), "USD"),
    (re.compile(rf"{_NUM}\s*(million|billion)\s*(?:dollars|usd)", re.I), "USD"),
    (re.compile(rf"{_NUM}\s*(കോടി|ലക്ഷം|करोड़|लाख)", re.I), "INR"),
    (re.compile(rf"(?:€|eur)\s*{_NUM}\s*(million|mn|m|billion|bn|thousand|k)?\b", re.I), "EUR"),
    (re.compile(rf"{_NUM}\s*(million|billion|thousand|m|bn|k)?\s*(?:euros?|eur)\b", re.I), "EUR"),
    (re.compile(rf"(?:£|gbp)\s*{_NUM}\s*(million|mn|m|billion|bn|thousand|k)?\b", re.I), "GBP"),
    (re.compile(rf"{_NUM}\s*(million|billion|thousand|m|bn|k)?\s*(?:pounds?|gbp)\b", re.I), "GBP"),
    (re.compile(rf"{_NUM}\s*(million|billion|thousand|m|bn|k)?\s*(?:dollars|usd)\b", re.I), "USD"),
]
COUNT_RE = re.compile(rf"{_NUM}\s*(?:people\s+)?(dead|killed|died|deaths|injured|hurt|missing|arrested|detained|hostages?|"
                      rf"casualties|victims|ships?|tankers?|planes?|jets?|drones?|missiles?|"
                      rf"മരിച്ചു|മരണം|പേർ|मौत|मारे|घायल)", re.I)
PCT_RE = re.compile(rf"{_NUM}\s*(%|percent|per cent)", re.I)
MULT = {"crore": 1e7, "cr": 1e7, "കോടി": 1e7, "करोड़": 1e7, "lakh": 1e5, "lac": 1e5, "lakhs": 1e5, "ലക്ഷം": 1e5, "लाख": 1e5,
        "million": 1e6, "mn": 1e6, "m": 1e6, "billion": 1e9, "bn": 1e9, "thousand": 1e3, "k": 1e3}
COUNT_KIND = {"dead": "deaths", "killed": "deaths", "died": "deaths", "deaths": "deaths", "casualties": "deaths", "victims": "deaths",
              "മരിച്ചു": "deaths", "മരണം": "deaths", "मौत": "deaths", "मारे": "deaths", "injured": "injured", "hurt": "injured",
              "घायल": "injured", "missing": "missing", "arrested": "arrests", "detained": "arrests", "hostage": "hostages",
              "hostages": "hostages", "ship": "ships", "ships": "ships", "tanker": "ships", "tankers": "ships", "plane": "aircraft",
              "planes": "aircraft", "jet": "aircraft", "jets": "aircraft", "drone": "drones", "drones": "drones", "missile": "missiles",
              "missiles": "missiles", "പേർ": "people"}


def _num(s: str) -> float | None:
    try:
        return float(re.sub(r"[,\s]", "", s))
    except ValueError:
        return None


def _fmt_money(v: float, cur: str) -> str:
    if cur == "INR":
        if v >= 1e7:
            return f"₹{v / 1e7:g} crore"
        if v >= 1e5:
            return f"₹{v / 1e5:g} lakh"
        return f"₹{v:,.0f}"
    sym = {"USD": "$", "EUR": "€", "GBP": "£"}.get(cur, cur + " ")
    if v >= 1e9:
        return f"{sym}{v / 1e9:g} billion"
    if v >= 1e6:
        return f"{sym}{v / 1e6:g} million"
    return f"{sym}{v:,.0f}"


def extract(text: str) -> list[dict]:
    """Figures claimed in one post: [{"kind": "amount (INR)", "value": 5e8, "label": "₹50 crore"}, ...]"""
    t = text or ""
    out, seen = [], set()
    for rx, cur in MONEY_RES:
        for m in rx.finditer(t):
            v = _num(m.group(1))
            if v is None:
                continue
            unit = (m.group(2) or "").lower() if m.lastindex and m.lastindex >= 2 else ""
            v *= MULT.get(unit, 1)
            if v < 1000:  # "Rs 50" alone is usually a price, not an event figure
                continue
            key = ("amount", cur, round(v))
            if key not in seen:
                seen.add(key)
                out.append({"kind": f"amount ({cur})", "value": v, "label": _fmt_money(v, cur)})
    for m in COUNT_RE.finditer(t):
        v = _num(m.group(1))
        word = m.group(2).lower()
        kind = COUNT_KIND.get(word, word)
        if v is None or v > 1e6:
            continue
        key = ("count", kind, v)
        if key not in seen:
            seen.add(key)
            out.append({"kind": kind, "value": v, "label": f"{v:g} {kind}"})
    return out


def _bucket(v: float) -> float:
    """Treat 49.5 crore and 50 crore as the same claim; 50 vs 500 crore as different."""
    if v <= 0:
        return 0
    from math import floor, log10

    mag = 10 ** floor(log10(v))
    return round(v / mag * 2) / 2 * mag


def narrative_details(members: list[Post]) -> dict:
    """Groups the figures in one narrative and flags conflicting versions."""
    by_kind: dict[str, Counter] = defaultdict(Counter)
    labels: dict[tuple, str] = {}
    first: dict[tuple, datetime] = {}
    for p in sorted(members, key=lambda x: x.timestamp):
        for f in extract(p.extra.get("text_en") or p.text) + (extract(p.text) if p.extra.get("text_en") else []):
            b = _bucket(f["value"])
            by_kind[f["kind"]][b] += 1
            labels.setdefault((f["kind"], b), f["label"])
            first.setdefault((f["kind"], b), p.timestamp)
    figures, conflicts = [], []
    for kind, cnt in by_kind.items():
        versions = [{"value": labels[(kind, b)], "posts": c, "first_seen": first[(kind, b)].isoformat()} for b, c in cnt.most_common(6)]
        figures.append({"kind": kind, "versions": versions})
        strong = [v for v in versions if v["posts"] >= 2]
        if len(strong) >= 2 or (len(versions) >= 3 and sum(v["posts"] for v in versions) >= 4):
            conflicts.append(f"Posts give different {kind} figures: "
                             + ", ".join(f"{v['value']} ({v['posts']} posts)" for v in versions[:4])
                             + ". The exact figure is not confirmed by the posts themselves.")
    return {"figures": figures, "conflicts": conflicts}


def ahead_of_sources(first_post: datetime, evidence: list[dict]) -> str:
    """If the first post came before any reliable report, say so (dates are day-precise)."""
    dates = []
    for e in evidence:
        if e.get("kind") in ("reliable news", "fact-check") and e.get("date"):
            try:
                dates.append(datetime.fromisoformat(e["date"][:10]).date())
            except ValueError:
                continue
    if not dates:
        return "No reliable outlet had reported this when the posts appeared (none found at all)."
    if first_post.date() < min(dates):
        return (f"The first posts appeared on {first_post:%d %b %Y}, before any reliable outlet reported it "
                f"(earliest report found: {min(dates):%d %b %Y}).")
    return ""
