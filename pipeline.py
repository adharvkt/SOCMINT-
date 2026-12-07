"""Runs the whole job:
collect -> keep relevant posts -> image hashes -> narratives (+ Gemini names) -> coordinated accounts
-> origins -> misinformation check (claims vs official posts, fact-checks and news) -> summary -> export."""
from __future__ import annotations

import logging
import re
import shutil
import time
import traceback
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone

from analysis import coordination, details, media_check, misinfo_check, narratives, origins, relevance, summary, translate
from analysis.ai import Gemini
from collectors.base import CollectParams, CollectResult
from core.config import RUNS_DIR, Settings
from core.media import fetch_and_hash
from core.schema import Interaction, Post, iso, parse_dt
from core.stealth import HttpClient
from core.textutil import telegram_links, topic_terms

log = logging.getLogger(__name__)
VERSION = "3.0.0"


@dataclass
class RunParams:
    topic: str
    start: datetime
    end: datetime
    platforms: list[str] = field(default_factory=lambda: ["x", "youtube", "telegram"])
    extra_terms: list[str] = field(default_factory=list)
    max_posts: int = 0  # 0 = no limit
    include_transcripts: bool = False
    telegram_seeds: list[str] = field(default_factory=list)
    use_telegago: bool = True
    lookback_hours: int = 0
    download_media: bool = True
    copost_window: int = 5
    creation_days: int = 7
    min_signals: int = 2
    min_group_size: int = 3
    fact_check: bool = True
    wayback: bool = False
    trusted_accounts: list[str] = field(default_factory=list)  # extra official accounts typed in the app
    use_ml: bool = True
    use_ai: bool = True
    translate: bool = True
    check_media: bool = True


def _p(progress, msg, frac):
    if progress:
        progress(msg, max(0.0, min(1.0, frac)))
    log.info(msg)


def cleanup_old_runs(days: int) -> None:
    cutoff = time.time() - days * 86400
    for d in RUNS_DIR.iterdir():
        if d.is_dir() and d.stat().st_mtime < cutoff:
            shutil.rmtree(d, ignore_errors=True)


# ------------------------------------------------------------------------------------------- collection
def collect_all(rp: RunParams, s: Settings, progress=None) -> tuple[list[CollectResult], dict]:
    cp = CollectParams(topic=rp.topic, start=rp.start - timedelta(hours=rp.lookback_hours), end=rp.end,
                       extra_terms=rp.extra_terms, max_posts=rp.max_posts,
                       include_transcripts=rp.include_transcripts, telegram_seeds=rp.telegram_seeds)
    results: list[CollectResult] = []
    extra_profiles: dict = {}

    def sub(lo, hi):
        return lambda m, f: _p(progress, m, lo + (hi - lo) * f)

    if "x" in rp.platforms:
        results.append(_collect_x(cp, s, sub(0.02, 0.3), extra_profiles))
    if "youtube" in rp.platforms:
        try:
            from collectors.youtube import YouTubeCollector

            results.append(YouTubeCollector(s).collect(cp, sub(0.3, 0.5)))
        except Exception as exc:
            results.append(CollectResult("youtube", status="failed", warnings=[f"YouTube collector crashed: {exc}"]))
    if "telegram" in rp.platforms:
        # channels linked from X / YouTube posts are strong leads for Telegram
        linked: dict[str, str] = {}
        for r in results:
            for p in r.posts:
                for ch, _ in telegram_links(" ".join(p.urls) + " " + p.text):
                    linked.setdefault(ch, f"linked from {p.platform}")
        try:
            from collectors.telegram_web import TelegramCollector

            tc = TelegramCollector(s)
            results.append(tc.collect(cp, sub(0.5, 0.75), extra_channels=linked, use_telegago=rp.use_telegago))
        except Exception as exc:
            results.append(CollectResult("telegram", status="failed", warnings=[f"Telegram collector crashed: {exc}"]))
    return results, extra_profiles


def collect_official(accounts: list[tuple[str, str]], rp: RunParams, s: Settings, progress=None) -> tuple[list[Post], list[str]]:
    """Posts of the trusted / official accounts in the time range. They are EVIDENCE for the misinformation check,
    not part of the posts about the topic."""
    out: list[Post] = []
    notes: list[str] = []
    start = rp.start - timedelta(hours=rp.lookback_hours)
    x_acc = [h for p, h in accounts if p == "x"][:15]
    tg_acc = [h for p, h in accounts if p == "telegram"][:15]
    if x_acc and "x" in rp.platforms and s.has_x:
        try:
            from collectors.x_twscrape import XTwscrapeCollector

            tw = XTwscrapeCollector(s)
            if tw.available():
                for i, h in enumerate(x_acc):
                    _p(progress, f"Official accounts: X @{h}", 0.755)
                    r = tw.collect(CollectParams(topic=f"from:{h}", start=start, end=rp.end, max_posts=100))
                    out += [p for p in r.posts if p.author_handle.lower() == h]
        except Exception as exc:
            notes.append(f"Official X accounts could not be read: {exc}")
    if tg_acc:
        try:
            from collectors.telegram_web import TelegramCollector

            tc = TelegramCollector(s)
            terms = topic_terms(rp.topic, rp.extra_terms)
            for h in tg_acc:
                _p(progress, f"Official accounts: Telegram {h}", 0.757)
                seen = set()
                for q in [None] + [t.lstrip("#") for t in terms[:2]]:
                    try:
                        page = tc.fetch(h, q=q)
                    except Exception:
                        continue
                    for raw in page["posts"]:
                        if raw["id"] in seen or not raw.get("ts") or not (start <= raw["ts"] <= rp.end):
                            continue
                        seen.add(raw["id"])
                        out.append(tc._to_post(raw, page["info"], rp.topic))
        except Exception as exc:
            notes.append(f"Official Telegram channels could not be read: {exc}")
    for p in out:
        p.extra["official"] = True
    return out, notes


def _collect_x(cp: CollectParams, s: Settings, progress, extra_profiles: dict) -> CollectResult:
    if not s.has_x:
        return CollectResult("x", status="skipped", warnings=["X skipped: add X_COOKIES to config.env."])
    from collectors.x_twscrape import check_cookies as _cc

    if s.x_cookies and _cc(s.x_cookies[0])[1]:
        bad = CollectResult("x", status="failed", method="cookie check")
        for pr in _cc(s.x_cookies[0])[1]:
            bad.warnings.append("X_COOKIES: " + pr)
        bad.warnings.append("Fix X_COOKIES in config.env (format: auth_token=xxxx; ct0=yyyy) and run again.")
        return bad
    from collectors.x_playwright import XPlaywrightCollector
    from collectors.x_twscrape import XTwscrapeCollector

    tw = XTwscrapeCollector(s)
    res = None
    if tw.available():
        res = tw.collect(cp, progress)
        extra_profiles.update(res.stats.pop("retweeter_profiles", {}))
        if res.posts:
            return res
    from collectors.x_twscrape import check_cookies

    if s.x_cookies and not check_cookies(s.x_cookies[0])[1]:
        progress("X: switching to the browser fallback", 0.5)
        fb = XPlaywrightCollector(s).collect(cp, progress)
        if res is not None:
            fb.warnings = res.warnings + ["twscrape returned nothing; browser fallback used."] + fb.warnings
        return fb
    return res or CollectResult("x", status="failed", warnings=["twscrape not installed and no cookies for the browser fallback."])


# ------------------------------------------------------------------------------------------- media
def hash_media(posts: list[Post], s: Settings, progress=None, max_avatars: int = 400, max_images: int = 250) -> None:
    """Downloads profile photos and post images in parallel and stores a perceptual hash for each."""
    client = HttpClient(min_delay=0.02, proxy=s.proxy)
    avatars = list(dict.fromkeys(p.author_avatar_url for p in posts if p.author_avatar_url))[:max_avatars]
    imgs = [(p, m) for p in sorted(posts, key=lambda x: -x.engagement) for m in p.media if m.type in ("photo", "thumbnail")][:max_images]
    _p(progress, f"Checking {len(avatars)} profile photos and {len(imgs)} images for reuse", 0.78)
    with ThreadPoolExecutor(max_workers=8) as ex:
        av_hash = dict(zip(avatars, ex.map(lambda u: fetch_and_hash(u, client)[0], avatars)))
        img_res = list(ex.map(lambda pm: fetch_and_hash(pm[1].url, client), imgs))
    for p in posts:
        p.author_avatar_phash = av_hash.get(p.author_avatar_url, "")
    for (p, m), (ph, path) in zip(imgs, img_res):
        m.phash, m.local_path = ph, path


def hash_profiles(profiles: dict, s: Settings) -> None:
    client = HttpClient(min_delay=0.02, proxy=s.proxy)
    todo = [d for d in list(profiles.values())[:200] if d.get("avatar") and not d.get("avatar_phash")]
    with ThreadPoolExecutor(max_workers=8) as ex:
        for d, h in zip(todo, ex.map(lambda d: fetch_and_hash(d["avatar"], client)[0], todo)):
            d["avatar_phash"] = h


# ------------------------------------------------------------------------------------------- analysis
def _samples(posts: list[Post], nid: int, reps: list[dict]) -> list[str]:
    rep_ids = [r["post_id"] for r in reps]
    members = [p for p in posts if p.narrative_id == nid]
    ordered = [p for p in members if p.post_id in rep_ids] + sorted([p for p in members if p.post_id not in rep_ids],
                                                                    key=lambda x: -x.engagement)
    out, seen = [], set()
    for p in ordered:
        t = re.sub(r"\s+", " ", p.text).strip()[:300]
        if t.lower() in seen:
            continue
        seen.add(t.lower())
        out.append(f"[{p.platform}] {t}")
        if len(out) >= 8:
            break
    return out


def analyse(posts: list[Post], interactions: list[Interaction], rp: RunParams, s: Settings, progress=None,
            extra_profiles: dict | None = None, official_posts: list[Post] | None = None, trusted: dict | None = None) -> dict:
    """Each step is protected: if one step fails, the others still run and the posts are never lost."""
    warnings: list[str] = []

    def safe(name, fn, default):
        try:
            return fn()
        except Exception as exc:
            log.error("%s failed:\n%s", name, traceback.format_exc())
            warnings.append(f"{name} failed ({type(exc).__name__}: {exc}). Other results are still shown.")
            return default

    ai = Gemini(s.gemini_api_key, s.gemini_model) if (rp.use_ai and s.gemini_api_key) else None

    # 1. narratives
    _p(progress, "Grouping posts into narratives", 0.86)
    nar = safe("Narrative grouping", lambda: narratives.build_narratives(posts, s.embedding_model, topic_terms(rp.topic, rp.extra_terms)), None)
    if nar is None:
        for p in posts:
            p.narrative_id = -1
        nar = {"narratives": [narratives._summary(-1, posts, [], posts[:3], label="All posts (grouping failed)")] if posts else [],
               "timeseries": safe("Timeline", lambda: narratives.timeseries(posts), []), "method": "failed"}
    nars = nar["narratives"]

    # 2. Gemini: readable names, summary, main claim
    if ai:
        _p(progress, "Gemini: naming narratives and finding the main claims", 0.88)
        named = [n for n in nars if n["id"] >= 0]
        views = safe("Gemini narrative names", lambda: ai.describe_narratives(
            rp.topic, named, {n["id"]: _samples(posts, n["id"], n["representative"]) for n in named}), {})
        for n in nars:
            v = views.get(n["id"])
            if not v:
                continue
            n["label"] = (v.get("title") or n["label"]).strip()[:90]
            n["description"] = v.get("summary", "")
            n["main_claim"] = v.get("main_claim", "")
            n["claim_type"] = v.get("claim_type", "")
            n["check_worthy"] = bool(v.get("check_worthy"))
            n["search_query"] = v.get("search_query", "")
            if v.get("about_topic") is False:
                n["off_topic"] = True

    # 3. coordinated accounts
    _p(progress, "Looking for accounts acting together", 0.91)
    coord = safe("Coordination detection", lambda: coordination.detect(
        posts, interactions, window_minutes=rp.copost_window, creation_days=rp.creation_days, min_signals=rp.min_signals,
        min_size=rp.min_group_size, extra_profiles=extra_profiles),
        {"groups": [], "graph": {"nodes": [], "edges": []}, "stats": {}, "accounts": []})
    flagged = {a["key"] for g in coord["groups"] if g["status"] == "coordinated" for a in g["accounts"]}

    # 4. origins
    _p(progress, "Tracing where each narrative started", 0.93)
    orig = safe("Origin tracing", lambda: origins.trace(posts, nars, rp.start - timedelta(hours=rp.lookback_hours),
                                                        lookback_used=rp.lookback_hours > 0), [])
    if rp.wayback:
        def _wb():
            client = HttpClient(min_delay=1.0)
            for o in orig[:8]:
                o["earliest_observed"]["archive_check"] = origins.wayback_check(o["earliest_observed"]["url"], client)
        safe("Wayback check", _wb, None)

    # 4b. English translation of non-English posts (original kept)
    tr_info = {"needed": 0, "translated": 0, "method": "off"}
    if rp.translate:
        _p(progress, "Translating non-English posts to English", 0.94)
        tr_info = safe("Translation", lambda: translate.translate_result(posts, nars, orig, ai), tr_info)
        if tr_info.get("needed") and not tr_info.get("translated"):
            warnings.append("Some posts are not in English but could not be translated. Add GEMINI_API_KEY to config.env "
                            "(or run: pip install deep-translator) to see English translations.")

    # 5a. details: figures people spread (amounts, deaths ...) and conflicting versions
    members = defaultdict(list)
    for p in posts:
        members[p.narrative_id].append(p)
    details_map = {}
    for n in nars:
        if n["id"] >= 0:
            n["details"] = details_map[n["id"]] = safe("Details check", lambda n=n: details.narrative_details(members[n["id"]]),
                                                       {"figures": [], "conflicts": []})

    # 5b. reused images (same picture from different accounts)
    images: list[dict] = []

    def _images():
        items = [(p.account_key, m.phash, p.url) for p in posts for m in p.media if m.phash]
        by_post = {p.url: p for p in posts}
        groups = defaultdict(set)
        for i, j, _ in coordination._hash_groups(items, max_dist=4):
            if items[i][0] != items[j][0]:
                groups[items[i][1]].update((i, j))
        for _h, idx in sorted(groups.items(), key=lambda kv: -len(kv[1]))[:10]:
            first = by_post[items[min(idx)][2]]
            url = next((m.url for m in first.media if m.phash and m.url.startswith("http")), "")
            images.append({"image": url, "posts": len(idx), "accounts": len({items[i][0] for i in idx}),
                           "example_post": first.url, "narrative": first.narrative_id})
    safe("Image reuse check", _images, None)

    # 6. misinformation check: claims vs official posts, fact-checks and news (ML + optional Gemini)
    mis = {"claims": [], "method": {}, "warnings": []}
    img_res: list[dict] = []
    if rp.fact_check:
        _p(progress, "Misinformation check: comparing claims with official posts, fact-checks and news", 0.95)
        fc_key = s.fact_check_api_key or s.youtube_api_key
        use_ml = rp.use_ml and s.use_ml_models
        mis = safe("Misinformation check", lambda: misinfo_check.check(
            posts, nars, rp.topic, s, trusted or misinfo_check.load_trusted(), official_posts or [], ai, fc_key, use_ml,
            s.max_claim_checks, lambda m, f: _p(progress, m, 0.95 + 0.015 * f)), mis)
        warnings += mis.get("warnings", [])
        _p(progress, "Checking key images", 0.966)
        img_res = safe("Image check", lambda: misinfo_check.check_images(posts, images, s, fc_key, use_ml, s.max_media_checks), [])

    # 7. AI-generated / edited images and video frames (Gemini vision, metadata, ELA)
    media_res: list[dict] = []
    if rp.check_media:
        _p(progress, "Checking key images and videos for editing / AI generation", 0.97)
        media_res = safe("Media check", lambda: media_check.check_media(
            media_check.pick_candidates(posts, nars, s.max_media_checks), ai, s.max_media_checks), [])
    ai_errors = ai.errors if ai else []
    return {"narratives": nars, "timeseries": nar["timeseries"], "narrative_method": nar["method"], "coordination": coord,
            "origins": orig, "analysis_warnings": warnings + ai_errors[:2],
            "misinformation": mis, "images": img_res, "translation": tr_info, "media": media_res, "_ai": ai}


def _dedupe(posts: list[Post]) -> list[Post]:
    out: dict[tuple, Post] = {}
    for p in posts:
        k = (p.platform, p.post_id)
        if k not in out or (p.engagement >= out[k].engagement):
            out[k] = p
    return list(out.values())


def _collector_row(r: CollectResult, kept: Counter) -> dict:
    return {"platform": r.platform, "status": r.status, "method": r.method, "warnings": r.warnings,
            "stats": r.stats, "leads": r.leads, "posts": len(r.posts), "kept": kept.get(r.platform, 0)}


def run(rp: RunParams, s: Settings, progress=None, previous: dict | None = None) -> dict:
    """Main entry point used by the UI and the CLI."""
    cleanup_old_runs(s.retention_days)
    t0 = time.time()
    rp.topic = rp.topic.strip()
    collected, extra_profiles = collect_all(rp, s, progress) if rp.platforms else ([], {})
    posts: list[Post] = [p for r in collected for p in r.posts]
    inter: list[Interaction] = [i for r in collected for i in r.interactions]
    if previous:
        posts = list(previous.get("_posts", [])) + posts
        inter = list(previous.get("_interactions", [])) + inter
        extra_profiles = {**previous.get("_extra_profiles", {}), **extra_profiles}
    posts = _dedupe(posts)
    trusted = misinfo_check.load_trusted(rp.trusted_accounts)
    official: list[Post] = list((previous or {}).get("_official", []))
    off_notes: list[str] = []
    if rp.platforms and trusted["accounts"] and rp.fact_check:
        new_off, off_notes = collect_official(trusted["accounts"], rp, s, progress)
        official += new_off
    handles = {h for _, h in trusted["accounts"]}
    official += [p for p in posts if p.author_handle.lower() in handles]
    official = _dedupe(official)

    _p(progress, "Keeping only posts about the topic", 0.76)
    try:
        posts, rel = relevance.filter_posts(posts, rp.topic, rp.extra_terms, s.embedding_model)
    except Exception as exc:
        log.error("relevance filter failed: %s", exc)
        rel = {"collected": len(posts), "kept": len(posts), "dropped": {}}
    for p in posts:
        if p.timestamp < rp.start:
            p.extra["lookback"] = True
    if rp.download_media and posts:
        try:
            hash_media(posts, s, progress)
            if extra_profiles:
                hash_profiles(extra_profiles, s)
        except Exception as exc:
            log.error("image check failed: %s", exc)

    if posts:
        an = analyse(posts, inter, rp, s, progress, extra_profiles, official, trusted)
    else:
        an = {"narratives": [], "timeseries": [], "narrative_method": "none",
              "coordination": {"groups": [], "graph": {"nodes": [], "edges": []}, "stats": {}, "accounts": []},
              "origins": [], "analysis_warnings": [], "misinformation": {"claims": [], "method": {}}, "images": [], "_ai": None}

    run_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + "_" + re.sub(r"[^A-Za-z0-9]+", "-", rp.topic).strip("-")[:40]
    if previous and previous.get("meta", {}).get("run_id"):
        run_id = previous["meta"]["run_id"]  # re-analysis keeps the same run folder
    rp_d = asdict(rp)
    rp_d["start"], rp_d["end"] = iso(rp.start), iso(rp.end)
    kept = Counter(p.platform for p in posts)
    result = {
        "meta": {"version": VERSION, "run_id": run_id, "topic": rp.topic, "start": iso(rp.start), "end": iso(rp.end),
                 "platforms": rp.platforms, "created_at": iso(datetime.now(timezone.utc)), "seconds": round(time.time() - t0),
                 "params": rp_d, "narrative_method": an["narrative_method"], "credentials": s.status(),
                 "ai_model": an["_ai"].model_used if an["_ai"] else "",
                 "ml_models": an.get("misinformation", {}).get("method", {})},
        "collectors": [_collector_row(r, kept) for r in collected],
        "platform_counts": [{"platform": pl, "kept": kept.get(pl, 0)} for pl in (rp.platforms or sorted(kept))],
        "relevance": rel,
        "posts": [p.to_dict() for p in sorted(posts, key=lambda x: x.timestamp)],
        "interactions": [i.to_dict() for i in inter],
        "narratives": an["narratives"],
        "timeseries": an["timeseries"],
        "coordination": an["coordination"],
        "origins": an["origins"],
        "misinformation": an.get("misinformation", {"claims": [], "method": {}}),
        "images": an.get("images", []),
        "official_posts": [p.to_dict() for p in sorted(official, key=lambda x: x.timestamp)][:500],
        "trusted": {"accounts": [f"{pl}:{h}" for pl, h in trusted["accounts"]], "sites": len(trusted["sites"]), "feeds": len(trusted["feeds"])},
        "translation": an.get("translation", {}),
        "media": an.get("media", []),
        "warnings": an["analysis_warnings"] + off_notes,
        "_posts": posts,
        "_interactions": inter,
        "_extra_profiles": extra_profiles,
        "_official": official,
    }
    result["summary"] = summary.rule_summary(result)
    ai = an["_ai"]
    if ai and ai.available and posts:
        _p(progress, "Gemini: writing the summary", 0.98)
        try:
            out = ai.executive_summary(summary.facts(result))
            if out:
                result["summary"] = {"summary": out.get("summary", ""), "ai": True}
        except Exception as exc:
            log.error("AI summary failed: %s", exc)
    from report.exporter import save_run

    _p(progress, "Saving JSON, CSV and HTML report", 0.99)
    save_run(result)
    _p(progress, "Done", 1.0)
    return result


def refresh_after_edit(result: dict) -> dict:
    """After an analyst merges/renames narratives: rebuild post records and origins, then save."""
    from report.exporter import save_run

    posts = result["_posts"]
    result["posts"] = [p.to_dict() for p in sorted(posts, key=lambda x: x.timestamp)]
    pr = result["meta"]["params"]
    result["origins"] = origins.trace(posts, result["narratives"],
                                      parse_dt(pr["start"]) - timedelta(hours=pr.get("lookback_hours", 0)),
                                      lookback_used=pr.get("lookback_hours", 0) > 0)
    save_run(result)
    return result


def reanalyse(result: dict, s: Settings, progress=None) -> dict:
    """Run the analysis again on the posts already collected (no new collection, no quota used)."""
    pr = dict(result["meta"]["params"])
    allowed = set(RunParams.__dataclass_fields__)
    rp = RunParams(**{**{k: v for k, v in pr.items() if k in allowed}, "start": parse_dt(pr["start"]), "end": parse_dt(pr["end"]),
                      "platforms": []})
    prev = {"_posts": result["_posts"], "_interactions": result["_interactions"],
            "_extra_profiles": result.get("_extra_profiles", {}), "_official": result.get("_official", []), "meta": {"run_id": result["meta"]["run_id"]}}
    out = run(rp, s, progress, previous=prev)
    out["meta"]["platforms"] = pr["platforms"]
    out["meta"]["params"]["platforms"] = pr["platforms"]
    out["collectors"] = result.get("collectors", [])
    out["platform_counts"] = [{"platform": pl, "kept": sum(1 for p in out["posts"] if p["platform"] == pl)} for pl in pr["platforms"]]
    from report.exporter import save_run

    save_run(out)
    return out
