"""Misinformation check: compares what people post with what reliable sources say.

No score is invented and the writing style is never used. For every narrative:

  1. CLAIM          - the checkable statement (Gemini's main claim, or the most typical post)
  2. EVIDENCE       - official accounts you trust (their posts in the same time range), published fact-checks
                      (Google Fact Check API + Indian fact-checker RSS feeds), news (Google News, GDELT)
  3. CLAIM MATCHING - is this claim already fact-checked? (multilingual sentence embeddings)
  4. NLI MODEL      - does each piece of evidence SUPPORT or CONTRADICT the claim? (mDeBERTa-XNLI, offline)
  5. NUMBERS        - amounts / deaths / arrests in the posts vs the figures in official posts and news
  6. CROWD          - how many posts in the narrative themselves say "fake", "old video", "police denied"
  7. GEMINI         - optional second opinion that reads the same evidence (and Google Search)

Images: Google Fact Check image search, reused images, CLIP image-text match and reverse-search links.
The result is a plain sentence with the sources and the posts that spread the claim.
"""
from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlparse

import numpy as np

from core import cache
from core.config import ROOT
from core.stealth import HttpClient

from . import claimcheck, mlmodels
from .details import extract as extract_figures
from .embed import embed

log = logging.getLogger(__name__)
TRUSTED_FILE = ROOT / "trusted_sources.txt"
FC_IMAGE_URL = "https://factchecktools.googleapis.com/v1alpha1/claims:imageSearch"

RESULT_TEXT = {
    "contradicted": "❌ Contradicted by reliable sources",
    "numbers_differ": "🔢 Numbers differ from official / news figures",
    "mixed": "⚖️ Sources disagree",
    "supported": "✅ Supported by reliable sources",
    "no_evidence": "❓ No reliable report found yet",
    "opinion": "💬 Opinion / no checkable fact",
    "not_checked": "⏭ Not checked (limit per run)",
}
RESULT_ORDER = ["contradicted", "numbers_differ", "mixed", "no_evidence", "supported", "opinion", "not_checked"]
DEBUNK_RE = re.compile(
    r"\b(fake|false|hoax|rumou?r|misleading|not true|untrue|fact[- ]?check|old (?:video|photo|image|clip)|edited|morphed|"
    r"deep ?fake|ai[- ]generated|denied|debunk\w*|clarif\w+|falso|falsa|bulo|faux|fausse|infox|gefälscht|palsu|hoaks|sahte|"
    r"фейк|ложь|مزيف|كاذب)\b|വ്യാജ|തെറ്റാണ്|കള്ളം|फर्जी|झूठ|अफवाह|भ्रामक|假新闻|谣言|デマ",
    re.I)
FALSE_RATING = claimcheck.FALSE_WORDS
TRUE_RATING = claimcheck.TRUE_WORDS


# ------------------------------------------------------------------------------------------------ trusted sources
def load_trusted(extra_lines: list[str] | None = None, path: Path = TRUSTED_FILE) -> dict:
    """Reads trusted_sources.txt (+ accounts typed in the app) -> {"accounts": [(platform, handle)], "sites": [], "feeds": []}."""
    out = {"accounts": [], "sites": [], "feeds": []}
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    for raw in lines + list(extra_lines or []):
        line = raw.split("#", 1)[0].strip() if not raw.strip().startswith("feed:") else raw.strip()
        if not line or ":" not in line:
            if line:  # a bare handle typed in the app: try X and Telegram
                h = line.lstrip("@").lower()
                out["accounts"] += [("x", h), ("telegram", h)]
            continue
        kind, val = line.split(":", 1)
        kind, val = kind.strip().lower(), val.strip()
        if kind in ("x", "twitter", "telegram", "tg", "youtube", "yt"):
            plat = {"twitter": "x", "tg": "telegram", "yt": "youtube"}.get(kind, kind)
            h = val.lstrip("@").rstrip("/").split("/")[-1].lower()
            if h:
                out["accounts"].append((plat, h))
        elif kind == "site" and val:
            out["sites"].append(val.lower().removeprefix("www."))
        elif kind == "feed" and val.startswith("http"):
            out["feeds"].append(val)
        elif kind in ("http", "https"):
            out["feeds"].append(line)
    out["accounts"] = list(dict.fromkeys(out["accounts"]))
    return out


def is_trusted_site(url: str, source: str, sites: list[str]) -> bool:
    host = urlparse(url or "").netloc.lower().removeprefix("www.")
    s = (source or "").lower()
    return any(host == d or host.endswith("." + d) or (d.split(".")[0] in s and len(d.split(".")[0]) > 3) for d in sites)


TRUSTED_BADGES = {"official": {"government", "business", "telegram"},
                  "all": {"government", "business", "telegram", "blue", "legacy"}, "none": set()}


def verified_handles(posts, mode: str = "official") -> set:
    """Accounts whose badge we trust. Paid blue ticks are NOT trusted by default: anyone can buy one,
    including scammers. Grey (government) and gold (business) X badges and verified Telegram channels are."""
    ok = TRUSTED_BADGES.get(mode, TRUSTED_BADGES["official"])
    return {p.author_handle.lower() for p in posts if (p.extra or {}).get("verified_type") in ok}


# ------------------------------------------------------------------------------------------------ fact-checker feeds
def fetch_feeds(feeds: list[str], client: HttpClient | None = None, max_age: float = 3 * 3600) -> list[dict]:
    client = client or HttpClient(min_delay=0.3)
    items: list[dict] = []
    for url in feeds:
        key = f"feed:{url}"
        hit = cache.cache_get(key, max_age=max_age)
        if hit is None:
            hit = []
            try:
                r = client.get(url, timeout=20)
                root = ET.fromstring(r.content)
                src = urlparse(url).netloc.removeprefix("www.")
                for it in root.iter("item"):
                    title = (it.findtext("title") or "").strip()
                    desc = re.sub(r"<[^>]+>", " ", it.findtext("description") or "")
                    date = ""
                    try:
                        date = parsedate_to_datetime(it.findtext("pubDate") or "").astimezone(timezone.utc).isoformat()
                    except Exception:
                        pass
                    if title:
                        hit.append({"kind": "fact-check", "title": title, "summary": re.sub(r"\s+", " ", desc).strip()[:500],
                                    "url": (it.findtext("link") or "").strip(), "source": src, "date": date,
                                    "rating": rating_from_text(title + " " + desc)})
            except Exception as exc:
                log.info("feed %s failed: %s", url, exc)
            cache.cache_set(key, hit)
        items += hit
    return items


def rating_from_text(text: str) -> str:
    t = (text or "").lower()
    for w in ("misleading", "false", "fake", "old video", "old image", "edited", "morphed", "ai-generated", "deepfake",
              "satire", "out of context", "missing context", "hoax", "scam", "not true"):
        if re.search(r"\b" + re.escape(w) + r"\b", t):
            return w.title()
    return ""


def _is_false_rating(r: str) -> bool:
    r = (r or "").lower()
    return bool(r) and any(w in r for w in FALSE_RATING)


def _is_true_rating(r: str) -> bool:
    r = (r or "").lower()
    return bool(r) and any(r.startswith(w) for w in TRUE_RATING) and not _is_false_rating(r)


# ------------------------------------------------------------------------------------------------ helpers
def _vecs(texts: list[str], model: str) -> tuple[np.ndarray, bool]:
    v, method = embed(texts, model)
    v = np.asarray(v, dtype=np.float32)
    norm = np.linalg.norm(v, axis=1, keepdims=True)
    norm[norm == 0] = 1
    return v / norm, method.startswith("sentence-transformers")


def _post_row(p) -> dict:
    return {"time": p.timestamp.isoformat(), "platform": p.platform, "account": p.author_handle, "url": p.url,
            "text": (p.extra.get("text_en") or p.text or "")[:300], "text_original": p.text[:300] if p.extra.get("text_en") else ""}


def _claim_for(n: dict) -> str:
    from .narratives import headline

    claim = (n.get("main_claim") or "").strip()
    if claim:
        return claim
    rep = (n.get("representative") or [{}])[0]
    text = rep.get("text_en") or rep.get("text") or ""
    first = headline(text, 220)
    if len(first) < 60:  # short first sentence: add the next one so the claim has its details
        from core.textutil import clean_for_nlp

        rest = re.split(r"(?<=[.!?])\s+", clean_for_nlp(text).strip())
        first = " ".join(rest[:2])[:260] if len(rest) > 1 else first
    return first


def _official_evidence(official_posts, trusted_handles: set) -> list[dict]:
    return [{"kind": "official", "title": (p.extra.get("text_en") or p.text)[:400], "summary": "",
             "url": p.url, "source": f"@{p.author_handle} ({p.platform})", "date": p.timestamp.isoformat(), "rating": ""}
            for p in official_posts if p.author_handle.lower() in trusted_handles or p.extra.get("official")]


def _numbers(det: dict, ev: list[dict]) -> list[dict]:
    """Figures people spread vs figures in official posts / fact-checks / reliable news about the SAME event.
    A figure 'differs' only if an official post or fact-check, or two different news outlets, give another value."""
    src: dict[str, list] = defaultdict(list)
    for e in ev:
        if e["kind"] in ("official", "fact-check", "reliable news"):
            for f in extract_figures(e.get("title", "") + " " + e.get("summary", "")):
                src[f["kind"]].append((f, e))
    out = []
    for fig in det.get("figures", []):
        found = src.get(fig["kind"])
        if not found:
            continue
        strong = [o for o in found if o[1]["kind"] in ("official", "fact-check")]
        outlets = {o[1]["source"] for o in found if o[1]["kind"] == "reliable news"}
        if not strong and len(outlets) < 2:
            continue
        base = strong or found
        o_vals = [o[0]["value"] for o in found]
        o_lab, o_ev = base[0][0]["label"], base[0][1]
        for v in fig["versions"][:4]:
            num = claimcheck._label_value(v["value"])
            if num is None:
                continue
            ok = any(abs(num - ov) <= 0.2 * ov for ov in o_vals)
            out.append({"detail": f"{v['value']} ({fig['kind']}, in {v['posts']} posts)", "status": "matches" if ok else "differs",
                        "sources_say": f"{o_ev['source']} says {o_lab}", "url": o_ev["url"]})
    return out


# ------------------------------------------------------------------------------------------------ main
def check(posts, narratives: list[dict], topic: str, s, trusted: dict, official_posts=None, ai=None, fc_key: str = "",
          use_ml: bool = True, max_claims: int = 10, progress=None) -> dict:
    """Returns {"claims": [...], "method": {...}, "warnings": [...]}. Also stores n["misinfo"] on each narrative."""
    warnings: list[str] = []
    members: dict[int, list] = defaultdict(list)
    for p in posts:
        members[p.narrative_id].append(p)
    handles = {h for _, h in trusted["accounts"]} | verified_handles(posts, getattr(s, "trust_verified", "official"))
    official_ev = _official_evidence(list(official_posts or []) + [p for p in posts if p.author_handle.lower() in handles], handles)
    feed_items = fetch_feeds(trusted["feeds"]) if trusted["feeds"] else []
    method = {"claim_matching": "", "nli": "", "gemini": bool(ai is not None and ai.available), "official_posts": len(official_ev),
              "feed_items": len(feed_items)}
    todo = sorted([n for n in narratives if n["id"] >= 0 and not n.get("off_topic")], key=lambda n: -n["size"])
    rows = []
    for i, n in enumerate(todo):
        if progress:
            progress(f"Misinformation check {i + 1}/{len(todo)}: {n['label'][:50]}", i / max(1, len(todo)))
        mem = sorted(members[n["id"]], key=lambda p: p.timestamp)
        claim = _claim_for(n)
        row = {"narrative_id": n["id"], "narrative": n["label"], "claim": claim, "result": "", "checked_by": [],
               "explanation": "", "fact_checks": [], "evidence": [], "numbers": [], "crowd": "", "ahead_of_sources": "",
               "posts": [_post_row(p) for p in mem[:15]], "posts_total": len(mem), "accounts_total": len({p.account_key for p in mem}),
               "first_post": _post_row(mem[0]) if mem else {}}
        crowd = sum(1 for p in mem if DEBUNK_RE.search((p.text or "") + " " + (p.extra.get("text_en") or "")))
        if crowd:
            row["crowd"] = f"{crowd} of {len(mem)} posts in this narrative themselves say it is fake, old, edited or denied."
        if n.get("check_worthy") is False or not claim:
            row["result"] = "opinion"
            row["explanation"] = "These posts share opinions, questions or general talk, not a single checkable fact."
            rows.append(row)
            continue
        by_trusted = [p for p in mem if p.author_handle.lower() in handles]
        if mem and (len(by_trusted) / len(mem) >= 0.3 or mem[0].author_handle.lower() in handles):
            row["result"] = "supported"
            row["checked_by"] = ["official account"]
            row["explanation"] = f"Posted by an official / verified account (@{(by_trusted or mem)[0].author_handle})."
            rows.append(row)
            continue
        if i >= max_claims:
            row["result"] = "not_checked"
            row["explanation"] = f"Only the {max_claims} biggest narratives are checked per run (MAX_CLAIM_CHECKS in config.env)."
            rows.append(row)
            continue

        # ---- evidence
        query = (n.get("search_query") or "").strip() or " ".join([topic.lstrip("#")] + n.get("keywords", [])[:4])
        since = mem[0].timestamp if mem else None
        try:
            ev, w = claimcheck.gather_evidence(claim, query, fc_key, since)
            warnings += w
        except Exception as exc:
            ev = []
            warnings.append(f"News / fact-check search failed: {exc}")
        for e in ev:
            if e["kind"] == "other" and is_trusted_site(e.get("url", ""), e.get("source", ""), trusted["sites"]):
                e["kind"] = "reliable news"
        pool = official_ev + [dict(e, summary=e.get("summary", "")) for e in ev] + feed_items
        if not pool:
            row["result"] = "no_evidence"
            row["explanation"] = "No official post, fact-check or news report about this was found."
            row["ahead_of_sources"] = claimcheck.details_ahead(since, ev)
            rows.append(row)
            continue
        texts = [claim] + [(e["title"] + ". " + e.get("summary", ""))[:600] for e in pool]
        V, semantic = _vecs(texts, s.embedding_model)
        sims = V[1:] @ V[0]
        if not semantic:  # without the embedding model: also count shared words
            sims = np.maximum(sims, np.array([claimcheck._overlap(claim, t) for t in texts[1:]], dtype=np.float32))
        method["claim_matching"] = "multilingual sentence embeddings" if semantic else "word overlap (install sentence-transformers for better matching)"
        # strict thresholds: a match must be about the SAME claim, not just the same topic (fewer false alarms)
        rel_thr, fc_thr = (0.55, 0.72) if semantic else (0.30, 0.60)
        ranked = sorted(range(len(pool)), key=lambda j: -sims[j])

        # ---- 1. already fact-checked?
        votes: list[tuple[str, str]] = []
        for j in ranked:
            e = pool[j]
            if e["kind"] != "fact-check" or sims[j] < fc_thr:
                continue
            row["fact_checks"].append({"publisher": e["source"], "rating": e.get("rating") or "fact-check article",
                                       "title": e["title"], "url": e["url"], "date": e.get("date", "")})
            if _is_false_rating(e.get("rating")):
                votes.append(("contradicts!", f"fact-check by {e['source']}"))
            elif _is_true_rating(e.get("rating")):
                votes.append(("supports", f"fact-check by {e['source']}"))
            if len(row["fact_checks"]) >= 3:
                break

        # ---- 2. NLI model: does the evidence support or contradict the claim?
        cand = [j for j in ranked if sims[j] >= rel_thr and pool[j]["kind"] in ("official", "fact-check", "reliable news")][:10]
        stances = {}
        if use_ml and cand:
            res = mlmodels.nli([(texts[j + 1], claim) for j in cand], s.nli_model)
            if res is None:
                method["nli"] = "not available (" + (mlmodels._nli["error"][:80] or "not installed") + ")"
            else:
                method["nli"] = s.nli_model.split("/")[-1]
                for j, sc in zip(cand, res):
                    stances[j] = mlmodels.stance(sc, strong=0.7)
                    if stances[j] == "contradicts" and sc["contradiction"] < 0.9:
                        stances[j] = "related"  # only very clear contradictions count
                    if stances[j] == "supports":
                        votes.append(("supports", f"NLI model vs {pool[j]['source']}"))
                    elif stances[j] == "contradicts":
                        strong = pool[j]["kind"] in ("official", "fact-check")
                        votes.append(("contradicts!" if strong else "contradicts", f"NLI model vs {pool[j]['source']}"))
        if not stances:  # no NLI model: two different reliable sources reporting the same words count as support
            close = [j for j in cand if pool[j]["kind"] in ("official", "reliable news") and claimcheck._overlap(claim, pool[j]["title"]) >= 0.5]
            srcs = list(dict.fromkeys(pool[j]["source"] for j in close))
            if len(srcs) >= 2:
                votes.append(("supports", "same report in " + ", ".join(srcs[:3])))
                for j in close:
                    stances[j] = "supports"
        for j in (cand or ranked[:5]):
            e = pool[j]
            row["evidence"].append({"kind": e["kind"], "source": e["source"], "title": e["title"][:300], "url": e["url"],
                                    "date": e.get("date", ""), "stance": stances.get(j, "related")})
        row["evidence"] = row["evidence"][:8]

        # ---- 3. numbers
        row["numbers"] = _numbers(n.get("details") or {}, [pool[j] for j in cand])
        if any(x["status"] == "differs" for x in row["numbers"]):
            votes.append(("numbers", "numbers check"))

        # ---- 4. Gemini (optional)
        if ai is not None and ai.available:
            figs = "; ".join(f"{f['kind']}: " + ", ".join(f"{v['value']} ({v['posts']} posts)" for v in f["versions"][:4])
                             for f in (n.get("details") or {}).get("figures", [])[:4])
            g_ev = [pool[j] for j in ranked[:20]]
            try:
                g = ai.verify_claim(claim, g_ev, (since or datetime.now(timezone.utc)).strftime("%d %b %Y"), grounded=True, figures=figs)
            except Exception as exc:
                g = None
                warnings.append(f"Gemini check failed: {exc}")
            if g:
                v = str(g.get("verdict", "")).lower()
                sure = str(g.get("confidence", "")).lower() == "high"
                if v in ("false", "misleading") and sure:
                    votes.append(("contradicts", "Gemini"))
                elif v == "true":
                    votes.append(("supports", "Gemini"))
                row["explanation"] = g.get("explanation", "")
                if g.get("what_is_true"):
                    row["explanation"] += " Accurate version: " + g["what_is_true"]
                for c in g.get("web_sources", [])[:3]:
                    row["evidence"].append({"kind": "web (Google Search)", "source": c["title"], "title": c["title"], "url": c["url"],
                                            "date": "", "stance": "related"})

        # ---- result
        strong_con = [b for st, b in votes if st == "contradicts!"]  # official account or published fact-check
        weak_con = list(dict.fromkeys(b for st, b in votes if st == "contradicts"))  # news / Gemini
        # a claim is "contradicted" only with an official / fact-check source, or two independent other sources
        con = strong_con + weak_con if (strong_con or len(weak_con) >= 2) else []
        sup = [b for st, b in votes if st == "supports"]
        num = any(st == "numbers" for st, _ in votes)
        if con and sup and not strong_con:
            row["result"] = "mixed"
        elif con:
            row["result"] = "contradicted"
        elif num:
            row["result"] = "numbers_differ"
        elif sup:
            row["result"] = "supported"
        else:
            row["result"] = "no_evidence"
        row["checked_by"] = list(dict.fromkeys(b for _, b in votes)) or ["no source said yes or no"]
        for e in row["evidence"]:  # a single weak contradiction is shown as "related", not as a verdict
            if e["stance"] == "contradicts" and not con:
                e["stance"] = "related"
        if not row["explanation"]:
            row["explanation"] = _explain(row, con, sup, num)
        row["ahead_of_sources"] = claimcheck.details_ahead(since, ev)
        rows.append(row)
    for r in rows:
        r["result_text"] = RESULT_TEXT[r["result"]]
    for n in narratives:
        n["misinfo"] = next((r for r in rows if r["narrative_id"] == n["id"]), None)
    rows.sort(key=lambda r: (RESULT_ORDER.index(r["result"]), -r["posts_total"]))
    return {"claims": rows, "method": method, "warnings": list(dict.fromkeys(warnings))}


def _explain(row, con, sup, num) -> str:
    if con:
        fc = next((f for f in row["fact_checks"] if _is_false_rating(f["rating"])), None)
        if fc:
            return f"{fc['publisher']} has published a fact-check on this claim: “{fc['rating']}”."
        src = next((e for e in row["evidence"] if e["stance"] == "contradicts"), None)
        return f"{src['source']} says something different from this claim." if src else "A reliable source says something different."
    if num:
        d = next(x for x in row["numbers"] if x["status"] == "differs")
        return f"The figure in the posts ({d['detail']}) does not match: {d['sources_say']}."
    if sup:
        src = next((e for e in row["evidence"] if e["stance"] == "supports"), None)
        return f"{src['source']} reports the same thing." if src else "Reliable sources report the same thing."
    if row["evidence"]:
        return "Related reports were found, but none clearly confirms or denies this exact claim."
    return "No official post, fact-check or news report about this was found yet."


# ------------------------------------------------------------------------------------------------ images
def check_images(posts, reused: list[dict], s, fc_key: str = "", use_ml: bool = True, limit: int = 12) -> list[dict]:
    """Key images: was this picture fact-checked before? does it match what the post says? where did it come from?"""
    from .misinfo import reverse_search_links

    by_url: dict[str, dict] = {}
    for r in reused:
        if r.get("image", "").startswith("http"):
            by_url[r["image"]] = {"image": r["image"], "post_url": r["example_post"], "posts": r["posts"], "accounts": r["accounts"],
                                  "narrative": r.get("narrative"), "text": "", "account": "", "notes": [
                                      f"The same picture was posted by {r['accounts']} different accounts."]}
    ranked = sorted(posts, key=lambda p: -((p.likes or 0) + 2 * (p.shares or 0) + (p.views or 0) / 100))
    for p in ranked:
        if len(by_url) >= limit:
            break
        img = next((m.url for m in p.media if m.type in ("photo", "thumbnail") and m.url.startswith("http")), "")
        if img and img not in by_url:
            by_url[img] = {"image": img, "post_url": p.url, "posts": 1, "accounts": 1, "narrative": p.narrative_id, "notes": [],
                           "text": (p.extra.get("text_en") or p.text or "")[:300], "account": p.author_handle}
    post_by_url = {p.url: p for p in posts}
    items = list(by_url.values())[:limit]
    for it in items:
        if not it["text"] and it["post_url"] in post_by_url:
            p = post_by_url[it["post_url"]]
            it["text"], it["account"] = (p.extra.get("text_en") or p.text or "")[:300], p.author_handle
        it["reverse_search"] = reverse_search_links(it["image"])
        it["fact_checks"] = []
    client = HttpClient(min_delay=0.3)
    if fc_key:
        for it in items:
            key = f"fcimg:{it['image']}"
            hit = cache.cache_get(key, max_age=24 * 3600)
            if hit is None:
                hit = []
                try:
                    r = client.get(FC_IMAGE_URL, params={"imageUri": it["image"], "key": fc_key, "pageSize": 3}, timeout=20)
                    if r.status_code == 200:
                        for res in r.json().get("results", []):
                            c = res.get("claim", {})
                            for rv in c.get("claimReview", [])[:1]:
                                hit.append({"publisher": rv.get("publisher", {}).get("name", ""), "rating": rv.get("textualRating", ""),
                                            "title": rv.get("title", "") or c.get("text", ""), "url": rv.get("url", "")})
                except Exception as exc:
                    log.info("fact-check image search failed: %s", exc)
                cache.cache_set(key, hit)
            it["fact_checks"] = hit
            for f in hit[:1]:
                it["notes"].append(f"This picture was fact-checked before by {f['publisher']}: “{f['rating']}”.")
    if use_ml and items:
        raws, texts, idx = [], [], []
        for k, it in enumerate(items):
            if not it["text"]:
                continue
            try:
                r = client.get(it["image"], timeout=20)
                if r.status_code == 200 and len(r.content) > 1000:
                    raws.append(r.content)
                    texts.append(it["text"])
                    idx.append(k)
            except Exception:
                pass
        sims = mlmodels.image_text_match(raws, texts, s.clip_model) if raws else None
        if sims:
            for k, sim in zip(idx, sims):
                if sim is not None and sim < 0.18:
                    items[k]["notes"].append("The picture does not seem to show what the post says (CLIP image-text check). "
                                             "It may be from another event - use the reverse search links.")
    return items