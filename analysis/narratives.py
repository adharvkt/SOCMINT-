"""Groups posts into narratives (what is being said) and builds volume over time."""
from __future__ import annotations

import logging
import re
from collections import Counter, defaultdict

import numpy as np
import pandas as pd
from sklearn.cluster import AgglomerativeClustering
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.preprocessing import normalize

from core.schema import Post, iso
from core.textutil import STOPWORDS, clean_for_nlp, detect_script_lang, maybe_transliterate_manglish

from .embed import embed

log = logging.getLogger(__name__)
MAX_NARRATIVES = 12
MIN_NARRATIVE_SIZE = 3


def prepare_texts(posts: list[Post], topic_terms: list[str] | None = None) -> list[str]:
    """Cleans text and removes the topic words themselves (they appear in every post and hide the real differences)."""
    pats = [re.compile(r"(?<![\w])#?" + re.escape(t.lstrip("#@")) + r"(?![\w])", re.I)
            for t in sorted(topic_terms or [], key=len, reverse=True) if len(t.lstrip("#@")) >= 3]
    out = []
    for p in posts:
        if not p.lang:
            p.lang = detect_script_lang(p.text)
        t = clean_for_nlp(p.text)
        if p.lang == "ml-Latn":
            t = maybe_transliterate_manglish(t)
        for pat in pats:
            t = pat.sub(" ", t)
        out.append(re.sub(r"\s+", " ", t).strip()[:1500])
    return out


def _stems(t: str) -> str:
    words = re.findall(r"(?u)[\w\u0900-\u097F\u0D00-\u0D7F]{3,}", t.lower())
    return " ".join(w[:5] if w.isascii() else w for w in words if w not in STOPWORDS)


def _family_merge(texts: list[str], labels: np.ndarray, thr: float = 0.17) -> np.ndarray:
    """Second pass for the TF-IDF fallback: join clusters that share the same key words
    (e.g. 'collapse / withdraw / monday' written in different sentences)."""
    docs = defaultdict(list)
    for t, lab in zip(texts, labels):
        if lab != -1:
            docs[lab].append(_stems(t))
    ids = sorted(docs)
    if len(ids) < 3:
        return labels
    # clusters made only of emojis, links or filler words have no key words -> leave them as they are
    ids = [i for i in ids if any(docs[i])]
    if len(ids) < 3:
        return labels
    try:
        W = normalize(TfidfVectorizer(sublinear_tf=True, token_pattern=r"(?u)\S+").fit_transform([" ".join(docs[i]) for i in ids])).toarray()
    except ValueError:
        return labels
    keep = np.linalg.norm(W, axis=1) > 0
    ids, W = [i for i, k in zip(ids, keep) if k], W[keep]
    if len(ids) < 3:
        return labels
    try:
        fam = AgglomerativeClustering(n_clusters=None, distance_threshold=1 - thr, metric="cosine", linkage="average").fit_predict(W)
    except ValueError as exc:
        log.info("family merge skipped: %s", exc)
        return labels
    remap = {cid: ids[list(fam).index(f)] for cid, f in zip(ids, fam)}
    return np.array([remap.get(l_, l_) for l_ in labels])


def _cluster(vecs: np.ndarray, method: str) -> np.ndarray:
    n = len(vecs)
    if n < 8:
        return np.zeros(n, dtype=int)
    ok = np.linalg.norm(vecs, axis=1) > 1e-9
    if not ok.all():  # empty vectors cannot be compared -> they become 'Other'
        out = np.full(n, -1, dtype=int)
        if ok.sum() >= 2:
            out[ok] = _cluster(vecs[ok], method)
        return out
    labels = None
    try:
        from sklearn.cluster import HDBSCAN

        mcs = max(3, int(n * 0.015))
        labels = HDBSCAN(min_cluster_size=mcs, min_samples=2, metric="euclidean", copy=True).fit_predict(vecs)
        n_clusters = len(set(labels)) - (1 if -1 in labels else 0)
        if n_clusters < 2 or (labels == -1).mean() > 0.7:
            labels = None
    except Exception as exc:
        log.info("HDBSCAN not used: %s", exc)
    if labels is None:
        thr = 0.45 if method.startswith("sentence") else 0.6
        labels = AgglomerativeClustering(n_clusters=None, distance_threshold=thr, metric="cosine",
                                         linkage="average").fit_predict(vecs)
        counts = Counter(labels)
        labels = np.array([lab if counts[lab] >= 3 else -1 for lab in labels])
    return labels


def _centroids(vecs, labels):
    cents = {}
    for lab in set(labels):
        if lab == -1:
            continue
        c = vecs[labels == lab].mean(axis=0)
        cents[lab] = c / (np.linalg.norm(c) + 1e-9)
    return cents


def _merge_similar(vecs, labels, thr=0.88):
    changed = True
    while changed:
        changed = False
        cents = _centroids(vecs, labels)
        keys = sorted(cents)
        for i, a in enumerate(keys):
            for b in keys[i + 1:]:
                if float(cents[a] @ cents[b]) > thr:
                    labels[labels == b] = a
                    changed = True
                    break
            if changed:
                break
    return labels


def _keywords(docs_by_cluster: dict[int, list[str]], top: int = 6) -> dict[int, list[str]]:
    ids = sorted(docs_by_cluster)
    if not ids:
        return {}
    joined = [" ".join(docs_by_cluster[i]) for i in ids]
    try:
        vec = TfidfVectorizer(token_pattern=r"(?u)[\wऀ-ॿഀ-ൿ][\wऀ-ॿഀ-ൿ']+", ngram_range=(1, 2), sublinear_tf=True,
                              stop_words=list(STOPWORDS), max_features=40000, min_df=1)
        X = vec.fit_transform(joined)
        vocab = np.array(vec.get_feature_names_out())
        out = {}
        for row, cid in enumerate(ids):
            scores = X[row].toarray().ravel()
            order = scores.argsort()[::-1]
            words: list[str] = []
            for j in order:
                w = vocab[j]
                if scores[j] <= 0:
                    break
                if w.isdigit() or sum(ch.isalpha() for ch in w) < 3 or any(w in x or x in w for x in words):
                    continue
                words.append(w)
                if len(words) >= top:
                    break
            out[cid] = words
        return out
    except ValueError:
        return {i: [] for i in ids}


def build_narratives(posts: list[Post], model_name: str, topic_terms: list[str] | None = None) -> dict:
    texts = prepare_texts(posts, topic_terms)
    usable = [i for i, t in enumerate(texts) if len(t) >= 8]
    for p in posts:
        p.narrative_id = -1
    if not usable:
        return {"narratives": [], "timeseries": [], "method": "none"}
    vecs, method = embed([texts[i] for i in usable], model_name)
    labels = _cluster(vecs, method)
    labels = _merge_similar(vecs, labels)
    if not method.startswith("sentence"):
        labels = _family_merge([texts[i] for i in usable], labels)
    # give 'noise' posts to the nearest narrative when they are close enough
    cents = _centroids(vecs, labels)
    if cents:
        cm = np.stack([cents[k] for k in sorted(cents)])
        keys = sorted(cents)
        thr = 0.5 if method.startswith("sentence") else 0.35
        for idx in np.where(labels == -1)[0]:
            sims = cm @ vecs[idx]
            if sims.max() >= thr:
                labels[idx] = keys[int(sims.argmax())]
    # keep the biggest narratives, renumber by size
    counts = Counter(l_ for l_ in labels if l_ != -1)
    keep = [lab for lab, c in counts.most_common(MAX_NARRATIVES) if c >= MIN_NARRATIVE_SIZE]
    remap = {lab: i for i, lab in enumerate(keep)}
    final = np.array([remap.get(l_, -1) for l_ in labels])
    for pos, i in enumerate(usable):
        posts[i].narrative_id = int(final[pos])
    vec_by_post = {usable[pos]: vecs[pos] for pos in range(len(usable))}

    docs: dict[int, list[str]] = {}
    for i, p in enumerate(posts):
        if p.narrative_id >= 0:
            docs.setdefault(p.narrative_id, []).append(texts[i])
    kw = _keywords(docs)
    narratives = []
    for nid in sorted(docs):
        idx = [i for i, p in enumerate(posts) if p.narrative_id == nid]
        members = [posts[i] for i in idx]
        c = np.mean([vec_by_post[i] for i in idx], axis=0)
        rep = sorted(idx, key=lambda i: -float(vec_by_post[i] @ c))[:3]
        narratives.append(_summary(nid, members, kw.get(nid, []), [posts[i] for i in rep]))
    other = [p for p in posts if p.narrative_id == -1]
    if other:
        narratives.append(_summary(-1, other, [], other[:3], label="Other / unclustered"))
    return {"narratives": narratives, "timeseries": timeseries(posts), "method": method}


def headline(text: str, max_len: int = 80) -> str:
    """A readable title from the most typical post: first sentence, no links / @ / #, max 80 characters."""
    t = clean_for_nlp(text)
    t = re.sub(r"\[transcript\].*", "", t)
    t = re.split(r"(?<=[.!?\n।])\s+", t.strip())[0] if t else ""
    t = re.sub(r"\s+", " ", t).strip(" -|:")
    if len(t) > max_len:
        t = t[:max_len].rsplit(" ", 1)[0] + "…"
    return t


def _summary(nid: int, members: list[Post], keywords: list[str], reps: list[Post], label: str = "") -> dict:
    ts = sorted(p.timestamp for p in members)
    auto = headline(reps[0].text) if reps else ""
    return {
        "id": nid,
        "label": label or (auto if len(auto) >= 12 else (" / ".join(keywords[:3]) if keywords else f"Narrative {nid + 1}")),
        "keywords": keywords,
        "size": len(members),
        "platforms": dict(Counter(p.platform for p in members)),
        "accounts": len({p.account_key for p in members}),
        "languages": dict(Counter(p.lang or "?" for p in members).most_common(4)),
        "first_seen": iso(ts[0]),
        "last_seen": iso(ts[-1]),
        "engagement": int(sum(p.engagement for p in members)),
        "views": int(sum(p.views or 0 for p in members)),
        "representative": [{"post_id": p.post_id, "platform": p.platform, "url": p.url,
                            "author": p.author_handle, "text": p.text[:280]} for p in reps],
        "verdict": "unreviewed",  # analyst: false / misleading / true / unverified
        "fact_checks": [],
    }


def timeseries(posts: list[Post]) -> list[dict]:
    if not posts:
        return []
    df = pd.DataFrame({"t": [p.timestamp for p in posts], "platform": [p.platform for p in posts],
                       "narrative": [p.narrative_id for p in posts]})
    df["t"] = pd.to_datetime(df["t"], utc=True)
    span = df["t"].max() - df["t"].min()
    freq = "h" if span <= pd.Timedelta(days=3) else "D"
    df["bucket"] = df["t"].dt.floor(freq)
    g = df.groupby(["bucket", "narrative", "platform"]).size().reset_index(name="count")
    g["bucket"] = g["bucket"].dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    g.attrs["freq"] = freq
    return g.to_dict("records")


def merge_narratives(result: dict, posts: list[Post], ids: list[int], new_label: str, model_name: str = "") -> None:
    """Analyst merge: posts of `ids` move into the first id; summaries are rebuilt."""
    if len(ids) < 2:
        return
    target = ids[0]
    for p in posts:
        if p.narrative_id in ids:
            p.narrative_id = target
    rebuild_summaries(result, posts, {target: new_label} if new_label else {})


def rebuild_summaries(result: dict, posts: list[Post], labels: dict[int, str] | None = None) -> None:
    old = {n["id"]: n for n in result.get("narratives", [])}
    groups: dict[int, list[Post]] = {}
    for p in posts:
        groups.setdefault(p.narrative_id, []).append(p)
    new = []
    for nid, members in sorted(groups.items()):
        prev = old.get(nid, {})
        kws = prev.get("keywords", [])
        label = (labels or {}).get(nid) or prev.get("label") or ("Other / unclustered" if nid == -1 else f"Narrative {nid + 1}")
        s = _summary(nid, members, kws, members[:3], label=label)
        s["verdict"] = prev.get("verdict", "unreviewed")
        s["fact_checks"] = prev.get("fact_checks", [])
        if prev.get("representative"):
            s["representative"] = prev["representative"]
        new.append(s)
    result["narratives"] = new
    result["timeseries"] = timeseries(posts)


