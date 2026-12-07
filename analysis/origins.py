"""Where each narrative started and how it spread across platforms.

Honest naming: we report the EARLIEST OBSERVED post, i.e. the first one in
the data we could collect. The true first post may be deleted, private, older
than the date range, or on a platform we do not cover.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import timedelta

from core.schema import Post, iso
from core.stealth import HttpClient
from core.textutil import X_STATUS_RE, YT_ID_RE, canonical_url, normalize_for_dupes, telegram_links

from .embed import char_tfidf_sparse


def _link_targets(p: Post) -> list[tuple[str, str]]:
    """Which platform/post does this post point to? -> [(platform, post_id)]"""
    out = []
    blob = " ".join(p.urls) + " " + p.text + " " + p.forwarded_from
    for m in YT_ID_RE.finditer(blob):
        out.append(("youtube", m.group(1)))
    for m in X_STATUS_RE.finditer(blob):
        out.append(("x", m.group(2)))
    for ch, pid in telegram_links(blob):
        out.append(("telegram", f"{ch}/{pid}" if pid else ch))
    return out


def trace(posts: list[Post], narratives: list[dict], window_start, lookback_used: bool = False) -> list[dict]:
    by_id = {(p.platform, p.post_id): p for p in posts}
    by_n: dict[int, list[Post]] = defaultdict(list)
    for p in posts:
        by_n[p.narrative_id].append(p)
    out = []
    for n in narratives:
        nid = n["id"]
        ps = sorted(by_n.get(nid, []), key=lambda x: x.timestamp)
        if not ps:
            continue
        first = ps[0]
        pushers, seen = [], set()
        for p in ps:
            if p.account_key in seen:
                continue
            seen.add(p.account_key)
            pushers.append({"account": p.author_handle, "account_key": p.account_key, "platform": p.platform,
                            "time": iso(p.timestamp), "url": p.url, "text": p.text[:200], "engagement": p.engagement,
                            "views": p.views})
            if len(pushers) >= 10:
                break
        first_by_platform = {}
        for p in ps:
            first_by_platform.setdefault(p.platform, p)
        order = sorted(first_by_platform.values(), key=lambda x: x.timestamp)
        path = [{"platform": p.platform, "first_seen": iso(p.timestamp), "account": p.author_handle, "url": p.url,
                 "lag_minutes": int((p.timestamp - first.timestamp).total_seconds() // 60)} for p in order]
        flows = _flows(ps, by_id)
        notes = []
        if first.timestamp - window_start < timedelta(hours=6) and not lookback_used:
            notes.append("The earliest observed post is close to the start of your date range - the narrative may have "
                         "started earlier. Re-run with an earlier start date (or enable 'look back').")
        if first.platform == "telegram" and first.forwarded_from:
            notes.append(f"The earliest observed Telegram post is itself a forward from {first.forwarded_from} - "
                         "the real source is upstream.")
        out.append({
            "narrative_id": nid, "label": n["label"],
            "earliest_observed": {"platform": first.platform, "account": first.author_handle, "account_key": first.account_key,
                                  "time": iso(first.timestamp), "url": first.url, "text": first.text[:300],
                                  "archive_check": ""},
            "first_pushers": pushers, "platform_path": path, "flows": flows, "notes": notes,
        })
    return out


def _flows(ps: list[Post], by_id: dict) -> list[dict]:
    """Cross-platform hops: by links (post on B links to content on A) and by copied text (same text later elsewhere)."""
    hops = Counter()
    first_hop = {}
    examples = {}
    for p in ps:
        for plat, pid in _link_targets(p):
            if plat == p.platform:
                continue
            src = by_id.get((plat, pid))
            when = src.timestamp if src else None
            if when and when > p.timestamp:
                continue
            k = (plat, p.platform, "link")
            hops[k] += 1
            if k not in first_hop or p.timestamp < first_hop[k]:
                first_hop[k] = p.timestamp
                examples[k] = p.url
    # copied text across platforms
    cand = [p for p in ps if len(normalize_for_dupes(p.text)) >= 30]
    if 1 < len(cand) <= 3000:
        X = char_tfidf_sparse([normalize_for_dupes(p.text)[:500] for p in cand])
        for i0 in range(0, len(cand), 400):
            block = (X[i0:i0 + 400] @ X.T).toarray()
            for bi, row in enumerate(block):
                a = cand[i0 + bi]
                for j in (row >= 0.85).nonzero()[0]:
                    b = cand[j]
                    if b.platform == a.platform or b.timestamp <= a.timestamp:
                        continue
                    k = (a.platform, b.platform, "copied text")
                    hops[k] += 1
                    if k not in first_hop or b.timestamp < first_hop[k]:
                        first_hop[k] = b.timestamp
                        examples[k] = b.url
    return [{"from": a, "to": b, "via": via, "count": c, "first_time": iso(first_hop[(a, b, via)]), "example": examples[(a, b, via)]}
            for (a, b, via), c in hops.most_common()]


def wayback_check(url: str, client: HttpClient | None = None) -> str:
    """Oldest archived copy of a URL in the Wayback Machine (free CDX API). '' if none."""
    client = client or HttpClient(min_delay=1.0)
    try:
        _, data = client.get_json("https://web.archive.org/cdx/search/cdx",
                                  {"url": canonical_url(url), "output": "json", "limit": 1, "fl": "timestamp,original"})
        if isinstance(data, list) and len(data) > 1:
            ts, orig = data[1][0], data[1][1]
            return f"https://web.archive.org/web/{ts}/{orig}"
    except Exception:
        pass
    return ""
