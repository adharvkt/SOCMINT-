"""Finds groups of accounts that appear to act together, and says WHY.

Signals (each one becomes a weighted link between two accounts):
  same_text        near-identical text (char n-gram cosine >= 0.85)
  co_posting       near-identical text posted within N minutes of each other
  same_link_burst  the same link shared by different accounts within N minutes
  created_together accounts created within N days of each other (and young)
  same_avatar      same / nearly the same profile photo (perceptual hash)
  same_media       same image or thumbnail posted by different accounts
  amplify          A retweets/quotes/forwards/replies to B repeatedly, or both ways
  co_amplify       accounts that amplify the same targets again and again

Groups = Louvain communities on that graph. A group is only called
"coordinated" when it shows at least MIN_GROUP_SIGNALS *different* signals,
which cuts false alarms from fans, news syndication and breaking-news bursts.
"""
from __future__ import annotations

import logging
import math
from collections import Counter, defaultdict
from datetime import timedelta
from itertools import combinations

import networkx as nx
import numpy as np

from core.config import DATA_DIR
from core.schema import Interaction, Post, iso
from core.textutil import canonical_url, normalize_for_dupes

from .embed import char_tfidf_sparse

log = logging.getLogger(__name__)

WEIGHTS = {"same_text": 3.0, "co_posting": 3.0, "same_link_burst": 2.0, "same_avatar": 3.0, "same_media": 2.0,
           "created_together": 1.0, "amplify": 1.5, "co_amplify": 2.0}
SIGNAL_NAMES = {
    "same_text": "Same or near-identical text",
    "co_posting": "Posted within minutes of each other",
    "same_link_burst": "Same link pushed in a burst",
    "created_together": "Accounts created around the same time",
    "same_avatar": "Reused profile photo",
    "same_media": "Reused image / video",
    "amplify": "Amplify each other",
    "co_amplify": "Amplify the same targets",
}


def load_whitelist() -> set[str]:
    p = DATA_DIR / "whitelist.txt"
    if not p.exists():
        p.write_text("# One account per line, e.g.  x:reuters   telegram:bbcnews   youtube:UCxxxx\n"
                     "# Known news / official accounts listed here are never put in coordination groups.\n", encoding="utf-8")
        return set()
    out = set()
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip().lower()
        if line and not line.startswith("#"):
            out.add(line)
    return out


class _Edges:
    def __init__(self):
        self.ev: dict[tuple[str, str], dict[str, list]] = defaultdict(lambda: defaultdict(list))

    def add(self, a: str, b: str, signal: str, evidence: dict) -> None:
        if a == b:
            return
        key = (a, b) if a < b else (b, a)
        lst = self.ev[key][signal]
        if len(lst) < 25:
            lst.append(evidence)
        else:
            lst[-1]["_more"] = lst[-1].get("_more", 0) + 1


def account_profiles(posts: list[Post], extra_profiles: dict | None = None) -> dict[str, dict]:
    prof: dict[str, dict] = {}
    for p in sorted(posts, key=lambda x: x.timestamp):
        a = prof.setdefault(p.account_key, {"key": p.account_key, "platform": p.platform, "handle": p.author_handle,
                                            "name": p.author_name, "created": None, "followers": None, "avatar": "",
                                            "avatar_phash": "", "posts": 0, "first_post": p.timestamp,
                                            "created_is_estimate": False, "narratives": set(), "following": None,
                                            "statuses": None})
        a["following"] = p.extra.get("author_following", a["following"])
        a["statuses"] = p.extra.get("author_posts", a["statuses"])
        a["posts"] += 1
        a.setdefault("first_post_url", p.url)
        a["created"] = p.author_created_at or a["created"]
        a["followers"] = p.author_followers if p.author_followers is not None else a["followers"]
        a["avatar"] = p.author_avatar_url or a["avatar"]
        a["avatar_phash"] = p.author_avatar_phash or a["avatar_phash"]
        a["created_is_estimate"] = a["created_is_estimate"] or bool(p.extra.get("created_is_estimate"))
        if p.narrative_id >= 0:
            a["narratives"].add(p.narrative_id)
    from core.schema import parse_dt

    for key, d in (extra_profiles or {}).items():
        if key not in prof:
            prof[key] = {"key": key, "platform": key.split(":")[0], "handle": d.get("handle", ""), "name": "",
                         "created": parse_dt(d.get("created")), "followers": d.get("followers"), "avatar": d.get("avatar", ""),
                         "avatar_phash": d.get("avatar_phash", ""), "posts": 0, "first_post": None,
                         "created_is_estimate": False, "narratives": set()}
    return prof


def profile_url(acc: dict) -> str:
    h, plat = acc.get("handle", ""), acc.get("platform", "")
    if plat == "x":
        return f"https://x.com/{h}" if h else ""
    if plat == "telegram":
        return f"https://t.me/{h}" if h else ""
    if plat == "youtube":
        cid = acc["key"].split(":", 1)[1]
        return f"https://www.youtube.com/channel/{cid}" if cid.startswith("UC") else (f"https://www.youtube.com/{h}" if h.startswith("@") else "")
    return ""


# ---------------------------------------------------------------------------------------------- signals
def _text_signals(posts: list[Post], E: _Edges, window: timedelta, sim_thr: float = 0.85) -> int:
    cand = [p for p in posts if p.kind != "retweet" and len(normalize_for_dupes(p.text)) >= 25]
    if len(cand) < 2:
        return 0
    norm = [normalize_for_dupes(p.text)[:600] for p in cand]
    X = char_tfidf_sparse(norm)
    pairs = 0
    n = X.shape[0]
    for i0 in range(0, n, 400):
        block = (X[i0:i0 + 400] @ X.T).toarray()
        for bi, row in enumerate(block):
            i = i0 + bi
            for j in np.where(row >= sim_thr)[0]:
                if j <= i:
                    continue
                a, b = cand[i], cand[j]
                if a.account_key == b.account_key:
                    continue
                dt = abs((a.timestamp - b.timestamp).total_seconds())
                ev = {"posts": [a.post_id, b.post_id], "urls": [a.url, b.url], "sim": round(float(row[j]), 3),
                      "seconds_apart": int(dt), "text": a.text[:160], "time": iso(min(a.timestamp, b.timestamp))}
                E.add(a.account_key, b.account_key, "same_text", ev)
                if dt <= window.total_seconds():
                    E.add(a.account_key, b.account_key, "co_posting", ev)
                pairs += 1
    return pairs


def _link_signals(posts: list[Post], E: _Edges, window: timedelta) -> int:
    by_url: dict[str, list[Post]] = defaultdict(list)
    for p in posts:
        for u in set(canonical_url(x) for x in p.urls):
            if u and u not in canonical_url(p.url):
                by_url[u].append(p)
    n = 0
    for u, ps in by_url.items():
        if len({p.account_key for p in ps}) < 3:
            continue
        ps = sorted(ps, key=lambda x: x.timestamp)
        for i, a in enumerate(ps):
            for b in ps[i + 1:]:
                dt = (b.timestamp - a.timestamp).total_seconds()
                if dt > window.total_seconds():
                    break
                if a.account_key != b.account_key:
                    E.add(a.account_key, b.account_key, "same_link_burst",
                          {"link": u, "seconds_apart": int(dt), "time": iso(a.timestamp), "posts": [a.post_id, b.post_id]})
                    n += 1
    return n


def _creation_signals(prof: dict[str, dict], E: _Edges, days: int, max_age_days: int = 365) -> int:
    accs = [a for a in prof.values() if a["created"] and a["first_post"]
            and (a["first_post"] - a["created"]).days <= max_age_days]
    accs.sort(key=lambda a: a["created"])
    n = 0
    win = timedelta(days=days)
    for i, a in enumerate(accs):
        for b in accs[i + 1:]:
            if b["created"] - a["created"] > win:
                break
            if a["platform"] != b["platform"]:
                continue
            if a["narratives"] and b["narratives"] and not (a["narratives"] & b["narratives"]):
                continue
            E.add(a["key"], b["key"], "created_together",
                  {"created": [iso(a["created"]), iso(b["created"])], "estimate": a["created_is_estimate"] or b["created_is_estimate"]})
            n += 1
    return n


def _hash_groups(items: list[tuple[str, str, str]], max_dist: int = 6) -> list[tuple[int, int, int]]:
    """items: (account_key, phash, ref). Returns index pairs (i, j, distance) that look alike."""
    valid = [(i, int(h, 16)) for i, (_, h, _) in enumerate(items) if h and len(h) == 16]
    if len(valid) < 2:
        return []
    idx = np.array([v[0] for v in valid])
    arr = np.array([v[1] for v in valid], dtype=np.uint64)
    out = []
    for s in range(0, len(arr), 512):
        x = np.bitwise_xor(arr[s:s + 512, None], arr[None, :])
        d = np.unpackbits(x.view(np.uint8).reshape(x.shape[0], x.shape[1], 8), axis=2).sum(axis=2)
        ii, jj = np.where(d <= max_dist)
        for a, b in zip(ii, jj):
            gi, gj = s + a, b
            if gi < gj:
                out.append((int(idx[gi]), int(idx[gj]), int(d[a, b])))
    return out


def _avatar_signals(prof: dict[str, dict], E: _Edges) -> int:
    items = [(k, a.get("avatar_phash", ""), a.get("avatar", "")) for k, a in prof.items() if a.get("avatar_phash")]
    pairs = _hash_groups(items)
    # a hash shared by a huge number of accounts is a platform default -> ignore
    deg = Counter()
    for i, j, _ in pairs:
        deg[i] += 1
        deg[j] += 1
    n = 0
    for i, j, d in pairs:
        if deg[i] > 40 or deg[j] > 40 or items[i][0] == items[j][0]:
            continue
        E.add(items[i][0], items[j][0], "same_avatar", {"distance": d, "avatars": [items[i][2], items[j][2]]})
        n += 1
    return n


def _media_signals(posts: list[Post], E: _Edges) -> int:
    items = []
    for p in posts:
        for m in p.media:
            if m.phash:
                items.append((p.account_key, m.phash, p.url))
    n = 0
    for i, j, d in _hash_groups(items, max_dist=4):
        if items[i][0] != items[j][0]:
            E.add(items[i][0], items[j][0], "same_media", {"distance": d, "posts": [items[i][2], items[j][2]]})
            n += 1
    return n


def _amplify_signals(inter: list[Interaction], E: _Edges) -> tuple[int, int]:
    cnt = Counter((i.src, i.dst) for i in inter if i.type in ("retweet", "quote", "forward", "reply") and i.src != i.dst)
    n1 = 0
    for (s, d), c in cnt.items():
        rev = cnt.get((d, s), 0)
        if c >= 2 or rev >= 1:
            E.add(s, d, "amplify", {"count": c + rev, "reciprocal": rev > 0})
            n1 += 1
    targets: dict[str, set[str]] = defaultdict(set)
    for i in inter:
        if i.type in ("retweet", "quote", "forward") and i.src != i.dst:
            targets[i.src].add(i.dst)
    by_target: dict[str, set[str]] = defaultdict(set)
    for s, ts in targets.items():
        for t in ts:
            by_target[t].add(s)
    shared = Counter()
    for t, srcs in by_target.items():
        if len(srcs) > 300:
            continue  # a mega-viral post: everyone shares it, not a signal
        for a, b in combinations(sorted(srcs), 2):
            shared[(a, b)] += 1
    n2 = 0
    for (a, b), c in shared.items():
        if c >= 2:
            common = sorted(targets[a] & targets[b])[:5]
            E.add(a, b, "co_amplify", {"shared_targets": c, "targets": common})
            n2 += 1
    return n1, n2


# ---------------------------------------------------------------------------------------------- groups
def detect(posts: list[Post], interactions: list[Interaction], window_minutes: int = 5, creation_days: int = 7,
           min_signals: int = 2, min_size: int = 3, extra_profiles: dict | None = None) -> dict:
    window = timedelta(minutes=window_minutes)
    wl = load_whitelist()
    prof = account_profiles(posts, extra_profiles)
    E = _Edges()
    stats = {
        "text_pairs": _text_signals(posts, E, window),
        "link_pairs": _link_signals(posts, E, window),
        "creation_pairs": _creation_signals(prof, E, creation_days),
        "avatar_pairs": _avatar_signals(prof, E),
        "media_pairs": _media_signals(posts, E),
    }
    stats["amplify_pairs"], stats["co_amplify_pairs"] = _amplify_signals(interactions, E)

    def white(k: str) -> bool:
        a = prof.get(k, {})
        return k.lower() in wl or f"{a.get('platform', '')}:{(a.get('handle') or '').lower()}" in wl or (a.get("handle") or "").lower() in wl

    G = nx.Graph()
    for (a, b), sigs in E.ev.items():
        if white(a) or white(b):
            continue
        w = sum(WEIGHTS[s] * min(3, len(ev)) for s, ev in sigs.items())
        # creation-time alone is too weak to join two accounts
        if set(sigs) == {"created_together"}:
            continue
        G.add_edge(a, b, weight=w, signals=sorted(sigs))
    if G.number_of_nodes() == 0:
        return {"groups": [], "graph": {"nodes": [], "edges": []}, "stats": stats, "accounts": _acc_out(prof)}

    comms = nx.algorithms.community.louvain_communities(G, weight="weight", seed=42, resolution=1.0)
    groups = []
    for comm in sorted(comms, key=len, reverse=True):
        if len(comm) < 2:
            continue
        sub = G.subgraph(comm)
        sig_ev: dict[str, list] = defaultdict(list)
        sig_accounts: dict[str, set] = defaultdict(set)
        for a, b in sub.edges():
            key = (a, b) if a < b else (b, a)
            for s, ev in E.ev[key].items():
                sig_ev[s].extend(ev)
                sig_accounts[s].update((a, b))
        # creation signal inside the group (pairs dropped from the graph above still count here)
        for a, b in combinations(sorted(comm), 2):
            key = (a, b) if a < b else (b, a)
            if key in E.ev and "created_together" in E.ev[key]:
                sig_ev["created_together"].extend(E.ev[key]["created_together"])
                sig_accounts["created_together"].update((a, b))
        n_types = len(sig_ev)
        members = [prof.get(k, {"key": k, "platform": k.split(":")[0], "handle": k.split(":", 1)[1]}) for k in comm]
        young = [m for m in members if m.get("created") and m.get("first_post") and (m["first_post"] - m["created"]).days <= 180]
        density = nx.density(sub)
        score = min(100, round(14 * n_types + 9 * math.log2(len(comm)) + 25 * density + 15 * (len(young) / len(comm))))
        status = "coordinated" if (n_types >= min_signals and len(comm) >= min_size) else "watchlist"
        if status == "watchlist" and not ({"same_text", "co_posting"} <= set(sig_ev) or n_types >= min_signals):
            continue
        groups.append({
            "id": len(groups) + 1,
            "status": status,
            "score": score,
            "confidence": "High" if score >= 70 else "Medium" if score >= 45 else "Low",
            "size": len(comm),
            "platforms": dict(Counter(m.get("platform", "?") for m in members)),
            "signals": {s: len(v) for s, v in sig_ev.items()},
            "reasons": _reasons(sig_ev, sig_accounts, members, window_minutes, prof),
            "accounts": sorted([_acc_row(m) for m in members], key=lambda r: r["first_post"] or ""),
            "label": "unreviewed",  # analyst: confirmed / benign / unsure
        })
    groups.sort(key=lambda g: (g["status"] != "coordinated", -g["score"]))
    for i, g in enumerate(groups):
        g["id"] = i + 1
    return {"groups": groups, "graph": _graph_out(G, groups, prof), "stats": stats, "accounts": _acc_out(prof)}


def _acc_row(m: dict) -> dict:
    return {"key": m.get("key"), "platform": m.get("platform"), "handle": m.get("handle"), "name": m.get("name", ""),
            "created": iso(m.get("created")), "created_is_estimate": m.get("created_is_estimate", False),
            "followers": m.get("followers"), "following": m.get("following"), "statuses": m.get("statuses"),
            "posts": m.get("posts", 0), "first_post": iso(m.get("first_post")),
            "avatar": m.get("avatar", ""), "profile_url": profile_url(m)}


def _acc_out(prof: dict) -> list[dict]:
    return [_acc_row(a) for a in prof.values()]


def _fmt_t(s: str | None) -> str:
    if not s:
        return "?"
    from core.timefmt import fmt

    return fmt(s)


def _handle(prof: dict, key: str) -> str:
    h = (prof.get(key, {}) or {}).get("handle") or key.split(":", 1)[-1]
    return h if h.startswith("@") else "@" + h


def _reasons(ev: dict[str, list], accs: dict[str, set], members: list[dict], window: int, prof: dict | None = None) -> list[str]:
    prof = prof or {}
    n = len(members)
    out = []
    if "same_text" in ev:
        ex = max(ev["same_text"], key=lambda e: e["sim"])
        out.append(f"{len(accs['same_text'])} of {n} accounts posted the same or almost the same text. "
                   f"Example: \u201c{ex['text'][:120]}\u201d")
    if "co_posting" in ev:
        tight = min(ev["co_posting"], key=lambda e: e["seconds_apart"])
        out.append(f"They posted that text within {window} minutes of each other "
                   f"(closest: {tight['seconds_apart']} second{'s' if tight['seconds_apart'] != 1 else ''} apart, {_fmt_t(tight['time'])}).")
    if "same_link_burst" in ev:
        links = Counter(e["link"] for e in ev["same_link_burst"]).most_common(2)
        out.append(f"{len(accs['same_link_burst'])} accounts pushed the same link within {window} minutes: "
                   + ", ".join(l_ for l_, _ in links))
    if "created_together" in ev:
        created = [m["created"] for m in members if m.get("created")]
        k = len(accs["created_together"])
        est = any(e.get("estimate") for e in ev["created_together"])
        if created:
            members_c = [m["created"] for m in members if m["key"] in accs["created_together"] and m.get("created")] or created
            out.append(f"{k} of {n} accounts were created between {min(members_c):%d %b %Y} and {max(members_c):%d %b %Y}"
                       + (" (Telegram dates are estimates from the oldest visible post)." if est else "."))
    if "same_avatar" in ev:
        out.append(f"{len(accs['same_avatar'])} accounts use the same or almost the same profile photo.")
    if "same_media" in ev:
        out.append(f"{len(accs['same_media'])} accounts posted the same image or video thumbnail.")
    if "amplify" in ev:
        total = sum(e["count"] for e in ev["amplify"])
        recip = sum(1 for e in ev["amplify"] if e["reciprocal"])
        out.append(f"They boosted each other {total} times (retweets, quotes, forwards, replies)"
                   + (", often in both directions." if recip else "."))
    if "co_amplify" in ev:
        tg = Counter(t for e in ev["co_amplify"] for t in e["targets"]).most_common(3)
        out.append(f"{len(accs['co_amplify'])} accounts kept boosting the same accounts: "
                   + ", ".join(_handle(prof, t) for t, _ in tg))
    plats = {m.get("platform") for m in members}
    if len(plats) > 1:
        out.append("Cross-platform: the group spans " + ", ".join(sorted(p for p in plats if p)) + ".")
    return out


def _graph_out(G: nx.Graph, groups: list[dict], prof: dict, max_nodes: int = 500) -> dict:
    gid = {}
    for g in groups:
        for a in g["accounts"]:
            gid[a["key"]] = g["id"]
    nodes = sorted(G.nodes(), key=lambda n: (n not in gid, -G.degree(n, weight="weight")))[:max_nodes]
    keep = set(nodes)
    return {
        "nodes": [{"id": n, "label": (prof.get(n, {}).get("handle") or n.split(":", 1)[-1])[:24],
                   "platform": n.split(":")[0], "group": gid.get(n, 0),
                   "url": profile_url(prof.get(n, {"key": n, "handle": n.split(":", 1)[-1], "platform": n.split(":")[0]}))
                          or prof.get(n, {}).get("first_post_url", ""),
                   "post_url": prof.get(n, {}).get("first_post_url", ""),
                   "title": f"{n} | created {iso(prof.get(n, {}).get('created')) or '?'} | followers {prof.get(n, {}).get('followers')}"}
                  for n in nodes],
        "edges": [{"from": a, "to": b, "value": round(d["weight"], 1), "title": ", ".join(SIGNAL_NAMES[s] for s in d["signals"])}
                  for a, b, d in G.edges(data=True) if a in keep and b in keep],
    }
