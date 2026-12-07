"""Standalone HTML report (one file, opens in any browser; charts load Plotly + vis-network from a CDN)."""
from __future__ import annotations

import json
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

TEMPLATES = Path(__file__).parent / "templates"
_env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html"]))


def _safe_json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str).replace("</", "<\\/")


def render(result: dict) -> str:
    slim = dict(result)
    slim["posts"] = result["posts"][:5000]
    slim.pop("official_posts", None)
    from core.timefmt import label, tz_name

    slim["_tz"], slim["_tz_label"] = tz_name(), (label() if tz_name() else "")
    return _env.get_template("report.html").render(data_json=_safe_json(slim), meta=result["meta"], icon=_icon())


def _icon() -> str:
    import base64

    from core.config import ROOT

    p = ROOT / "assets" / "icon-64.png"
    return "data:image/png;base64," + base64.b64encode(p.read_bytes()).decode() if p.exists() else ""


def graph_html(graph: dict, height: int = 560) -> str:
    """Interactive coordination network (used inside the Streamlit app too)."""
    return _env.get_template("graph.html").render(graph_json=_safe_json(graph), height=height)
