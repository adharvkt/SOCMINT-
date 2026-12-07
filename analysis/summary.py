"""Builds the short plain-English summary shown on the Overview page. Only facts - no scores."""
from __future__ import annotations

from core.timefmt import fmt

PLAT = {"x": "X", "youtube": "YouTube", "telegram": "Telegram"}


def _t(s: str | None) -> str:
    if not s:
        return "?"
    return fmt(s, with_year=False)


def facts(result: dict) -> dict:
    nars = [n for n in result["narratives"] if n["id"] >= 0 and not n.get("off_topic")]
    groups = [g for g in result["coordination"]["groups"] if g["status"] == "coordinated"]
    orig = {o["narrative_id"]: o for o in result["origins"]}
    rel = result.get("relevance", {})
    claims = (result.get("misinformation") or {}).get("claims", [])
    return {
        "topic": result["meta"]["topic"],
        "time_range": f"{_t(result['meta']['start'])} to {_t(result['meta']['end'])}",
        "posts_relevant": len(result["posts"]),
        "narrative_count": len(nars),
        "posts_collected": rel.get("collected", len(result["posts"])),
        "posts_per_platform": {PLAT.get(c["platform"], c["platform"]): c["kept"] for c in result.get("platform_counts", [])},
        "platform_problems": [f"{PLAT.get(c['platform'], c['platform'])}: {c['warnings'][0]}" for c in result["collectors"]
                              if c["status"] in ("failed", "skipped") and c["warnings"]],
        "narratives": [{"title": n["label"], "posts": n["size"], "platforms": n["platforms"], "first_seen": n["first_seen"],
                        "started_on": orig.get(n["id"], {}).get("earliest_observed", {}).get("platform"),
                        "started_by": orig.get(n["id"], {}).get("earliest_observed", {}).get("account"),
                        "spread_path": [p["platform"] for p in orig.get(n["id"], {}).get("platform_path", [])]}
                       for n in nars[:6]],
        "coordinated_groups": [{"accounts": g["size"], "platforms": g["platforms"], "reasons": g["reasons"][:3]} for g in groups[:5]],
        "claims": [{"claim": c["claim"], "result": c.get("result_text", ""), "why": c.get("explanation", ""),
                    "posts": c.get("posts_total", 0)} for c in claims[:6]],
    }


def rule_summary(result: dict) -> dict:
    f = facts(result)
    if not f["posts_relevant"]:
        probs = f["platform_problems"]
        text = (f"No posts about “{f['topic']}” were found from {f['time_range']}. "
                + ("Collection problems: " + " | ".join(probs) if probs else
                   "The platforms worked but returned nothing about this topic in this time. Try a longer time range or other words."))
        return {"summary": text, "ai": False}
    lines = []
    plats = ", ".join(f"{v} on {k}" for k, v in f["posts_per_platform"].items() if v) or "none"
    lines.append(f"{f['posts_relevant']} posts about “{f['topic']}” ({plats}) from {f['time_range']}.")
    if f["narratives"]:
        top = f["narratives"][0]
        lines.append(f"{f['narrative_count']} narratives. The biggest is “{top['title']}” ({top['posts']} posts).")
        if top.get("started_on"):
            path = " → ".join(PLAT.get(p, p) for p in top["spread_path"])
            lines.append(f"It started on {PLAT.get(top['started_on'], top['started_on'])} (@{(top['started_by'] or '').lstrip('@')})"
                         + (f" and spread {path}." if len(top["spread_path"]) > 1 else "."))
    g = f["coordinated_groups"]
    lines.append(f"{len(g)} group(s) of accounts appear to act together." if g else "No groups of accounts acting together were found.")
    bad = [c for c in f["claims"] if c["result"].startswith(("❌", "🔢", "⚖️"))]
    if bad:
        lines.append(f"{len(bad)} claim(s) do not match what reliable sources say - see the Misinformation tab.")
    return {"summary": " ".join(lines), "ai": False}
