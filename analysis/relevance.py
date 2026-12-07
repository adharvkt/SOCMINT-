"""Keeps only posts that are really about the topic and have real text.

Removes: emoji-only / one-word replies ("Thanks", "Okgood"), and posts that
platform search returned but that do not talk about the topic.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter

import numpy as np

from core.schema import Post
from core.textutil import clean_for_nlp, matches_topic, topic_terms

# Very common words that are NOT enough on their own to say a post is about the topic.
COMMON = set("""
security bank banks news update updates live breaking report reports latest today world india indian global official
government police people new war attack attacks crisis collapse market price prices video watch says said company
group party state city country international national local public school health money business tech technology
crypto coin token exchange app online service services support team community channel media social post posts
alert alerts issue problem problems scam fraud fake real true time year day week month first last big top best
card cards scheme schemes rule rules plan plans free price offer apply status list check video videos shorts
viral trending hindi english tamil malayalam kannada telugu bharat india kerala""".split())


def letters(text: str) -> int:
    return sum(1 for ch in text if unicodedata.category(ch).startswith("L"))


def junk_reason(text: str) -> str:
    t = clean_for_nlp(text)
    t = re.sub(r"[^\w\sऀ-ॿഀ-ൿက-႟]", " ", t)
    words = [w for w in t.split() if letters(w) >= 2]
    if letters(t) < 12 or len(words) < 3:
        return "too short / emoji only"
    return ""


def distinctive_tokens(topic: str, extra: list[str] | None = None) -> list[str]:
    """One identifying word per search term (the longest uncommon one), e.g. 'ayushman' from
    'Ayushman card', 'hormuz' from 'Hormuz security'. Everyday words like 'card', 'bank', 'bharat'
    alone are not enough, otherwise unrelated posts slip in."""
    toks = []
    for term in topic_terms(topic, extra):
        words = [w.lower() for w in re.split(r"[\s_]+", term.lstrip("#@"))]
        words = [w for w in words if len(w) >= 4 and w not in COMMON and not w.isdigit()]
        if not words:
            continue
        latin = [w for w in words if w.isascii() and len(w) >= 5]
        if len(words) == 1:
            toks.append(words[0])
        elif latin:
            toks.extend(latin)
        else:
            toks.append(max(words, key=len))
    return list(dict.fromkeys(toks))


def is_relevant(post: Post, terms: list[str], tokens: list[str]) -> bool:
    blob = f"{post.text} {' '.join(post.hashtags)} {' '.join(post.urls)}"
    if matches_topic(blob, terms):
        return True
    low = blob.lower()
    return any(re.search(rf"(?<![a-z]){re.escape(t)}", low) for t in tokens)


def filter_posts(posts: list[Post], topic: str, extra: list[str] | None, model_name: str = "",
                 semantic_threshold: float = 0.45) -> tuple[list[Post], dict]:
    terms = topic_terms(topic, extra)
    tokens = distinctive_tokens(topic, extra)
    kept, maybe, dropped = [], [], Counter()
    for p in posts:
        jr = junk_reason(p.text)
        if jr:
            dropped[jr] += 1
            continue
        (kept if is_relevant(p, terms, tokens) else maybe).append(p)
    # meaning-based second chance (only when the multilingual model is available)
    if maybe:
        rescued = _semantic_rescue(maybe, topic, extra, model_name, semantic_threshold)
        kept += rescued
        dropped["not about the topic"] += len(maybe) - len(rescued)
    for p in kept:
        p.extra["relevant"] = True
    return kept, {"collected": len(posts), "kept": len(kept), "dropped": dict(dropped)}


def _semantic_rescue(posts: list[Post], topic: str, extra, model_name: str, thr: float) -> list[Post]:
    try:
        from .embed import embed

        query = " ".join([topic.lstrip("#")] + list(extra or []))
        vecs, method = embed([query] + [clean_for_nlp(p.text)[:800] for p in posts], model_name)
        if not method.startswith("sentence"):
            return []
        sims = vecs[1:] @ vecs[0]
        return [p for p, s in zip(posts, np.asarray(sims)) if s >= thr]
    except Exception:
        return []
