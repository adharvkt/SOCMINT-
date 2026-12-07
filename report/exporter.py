"""Writes every run to data/runs/<run_id>/ as JSON, CSV and a standalone HTML report."""
from __future__ import annotations

import csv
import json
from pathlib import Path

from core.config import RUNS_DIR
from core.schema import Interaction, Post, parse_dt

FILES = {
    "posts.csv": "All posts (flat table)",
    "posts.json": "All posts with full details",
    "narratives.json": "Narratives + volume over time",
    "coordination_groups.json": "Coordinated groups with reasons",
    "accounts.csv": "Every account seen",
    "interactions.csv": "Amplification links (retweet, quote, forward, reply, mention)",
    "origins.json": "Earliest observed posts and cross-platform spread",
    "misinformation_claims.csv": "Every claim: result, why, sources, posts that spread it",
    "misinformation.json": "Misinformation check in full (evidence, fact-checks, numbers, images)",
    "run.json": "Everything in one file (re-open in the app)",
    "report.html": "Standalone HTML report",
}


def public(result: dict) -> dict:
    return {k: v for k, v in result.items() if not k.startswith("_")}


def _csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    cols = list(dict.fromkeys(k for r in rows for k in r))
    with path.open("w", newline="", encoding="utf-8-sig") as f:  # utf-8-sig: opens cleanly in Excel (Malayalam text)
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v) for k, v in r.items()})


def save_run(result: dict) -> Path:
    d = RUNS_DIR / result["meta"]["run_id"]
    d.mkdir(parents=True, exist_ok=True)
    result["meta"]["run_dir"] = str(d)
    pub = public(result)
    posts = result.get("_posts") or [Post.from_dict(p) for p in result["posts"]]
    nar_label = {n["id"]: n["label"] for n in result["narratives"]}
    rows = []
    for p in posts:
        r = p.to_row()
        r["text_english"] = p.extra.get("text_en") or p.text
        r["language"] = p.extra.get("lang_name", "")
        r["narrative"] = nar_label.get(p.narrative_id, "")
        rows.append(r)
    _csv(d / "posts.csv", rows)
    (d / "posts.json").write_text(json.dumps(pub["posts"], ensure_ascii=False, indent=1), encoding="utf-8")
    (d / "narratives.json").write_text(json.dumps({"narratives": pub["narratives"], "timeseries": pub["timeseries"]},
                                                  ensure_ascii=False, indent=1), encoding="utf-8")
    (d / "coordination_groups.json").write_text(json.dumps({k: v for k, v in pub["coordination"].items() if k != "accounts"},
                                                           ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    _csv(d / "accounts.csv", pub["coordination"].get("accounts", []))
    _csv(d / "interactions.csv", pub["interactions"])
    _csv(d / "misinformation_claims.csv", claim_rows(pub))
    (d / "misinformation.json").write_text(json.dumps({"claims": (pub.get("misinformation") or {}).get("claims", []),
                                                       "images": pub.get("images", []), "media": pub.get("media", [])},
                                                      ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    (d / "origins.json").write_text(json.dumps(pub["origins"], ensure_ascii=False, indent=1), encoding="utf-8")
    (d / "run.json").write_text(json.dumps(pub, ensure_ascii=False, default=str), encoding="utf-8")
    from .html_report import render

    (d / "report.html").write_text(render(pub), encoding="utf-8")
    return d


def claim_rows(res: dict) -> list[dict]:
    """One flat row per claim (used by the CSV and the Export tab)."""
    out = []
    for c in (res.get("misinformation") or {}).get("claims", []):
        fp = c.get("first_post") or {}
        out.append({"narrative": c["narrative"], "claim": c["claim"], "result": c.get("result_text", c["result"]),
                    "why": c.get("explanation", ""), "checked_by": " | ".join(c.get("checked_by", [])),
                    "fact_checks": " | ".join(f"{f['publisher']}: {f['rating']} ({f['url']})" for f in c.get("fact_checks", [])),
                    "numbers": " | ".join(f"{x['detail']} -> {x['status']} ({x['sources_say']})" for x in c.get("numbers", [])),
                    "sources": " | ".join(f"{e['source']} [{e['stance']}] {e['url']}" for e in c.get("evidence", [])),
                    "posts_spreading_it": c.get("posts_total", 0), "first_posted_by": fp.get("account", ""),
                    "first_post_time_utc": fp.get("time", ""), "first_post_link": fp.get("url", ""),
                    "post_links": " | ".join(p["url"] for p in c.get("posts", []))})
    return out


def load_run(run_dir: str | Path) -> dict:
    d = Path(run_dir)
    result = json.loads((d / "run.json").read_text(encoding="utf-8"))
    result["_posts"] = [Post.from_dict(p) for p in result["posts"]]
    result["_interactions"] = [Interaction(**{**i, "timestamp": parse_dt(i.get("timestamp"))}) for i in result.get("interactions", [])]
    result["_extra_profiles"] = {}
    result["_official"] = [Post.from_dict(p) for p in result.get("official_posts", [])]
    return result


def list_runs() -> list[Path]:
    return sorted([p for p in RUNS_DIR.iterdir() if (p / "run.json").exists()], reverse=True)
