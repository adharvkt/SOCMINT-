"""SOCMINT Coordinated Activity & Misinformation Detector - web UI.

Start it with:   python -m streamlit run app.py
"""
from __future__ import annotations

import html
import io
import json
import logging
import zipfile
from datetime import date, datetime, time as dtime, timedelta, timezone
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st
import streamlit.components.v1 as components

import pipeline
from analysis import narratives as narr
from core.config import ROOT, load_settings
from core.timefmt import fmt, label as tz_label, tz
from report.exporter import claim_rows, list_runs, load_run
from report.html_report import graph_html

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
ICON = ROOT / "assets" / "icon.png"
st.set_page_config(page_title="SOCMINT Detector", page_icon=str(ICON) if ICON.exists() else None, layout="wide",
                   initial_sidebar_state="expanded", menu_items={})

PLAT = {"x": "X", "youtube": "YouTube", "telegram": "Telegram"}
PCOLORS = {"X": "#111827", "YouTube": "#dc2626", "Telegram": "#229ed9"}
POST_LIMITS = {"No limit": 0, "50": 50, "100": 100, "200": 200, "500": 500, "1000": 1000}
st.markdown("""<style>
#MainMenu, [data-testid="stMainMenu"], footer, [data-testid="stDecoration"], .stAppDeployButton,
[data-testid="stAppDeployButton"], [data-testid="stStatusWidget"], [data-testid="stToolbarActions"]
{display:none !important; visibility:hidden !important;}
[data-testid="stSidebarCollapsedControl"], [data-testid="stExpandSidebarButton"], [data-testid="stSidebarCollapseButton"]
{display:flex !important; visibility:visible !important;}
.runstate{position:fixed;top:14px;right:22px;z-index:1000000;padding:5px 14px;border-radius:999px;font-size:13px;font-weight:600;
 box-shadow:0 1px 4px rgba(0,0,0,.15);font-family:sans-serif;max-width:46vw;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.runstate.running{background:#dcfce7;color:#166534;border:1px solid #86efac}
.runstate.stopped{background:#f3f4f6;color:#374151;border:1px solid #d1d5db}
.runstate.error{background:#fee2e2;color:#991b1b;border:1px solid #fca5a5}
.runstate .dot{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:7px;vertical-align:middle;background:currentColor}
.runstate.running .dot{animation:pulse 1s infinite}
@keyframes pulse{0%{opacity:1}50%{opacity:.25}100%{opacity:1}}
header[data-testid="stHeader"] {background: transparent;}
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');
html, body, [class*="css"] {font-family: Inter, system-ui, sans-serif;}
.small{font-size:13px;color:#4b5563}
.muted{color:#64748B;font-size:13px}
.intro{color:#475569;font-size:14px;margin:4px 0 14px}
.runline{font-size:15px;color:#334155;margin:4px 0 6px}
.card{background:#fff;border:1px solid #E2E8F0;border-radius:12px;padding:18px 20px;margin:0 0 16px}
.card h3,.sec{margin:0 0 10px;font-size:17px;color:#0F172A}
.card ul{margin:0;padding-left:20px;line-height:1.6;font-size:15px;color:#1E293B}
.kpis{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:12px;margin:0 0 16px}
@media (max-width: 900px){.kpis{grid-template-columns:repeat(2,minmax(0,1fr))}}
.kpi{background:#fff;border:1px solid #E2E8F0;border-radius:12px;padding:14px 16px;display:flex;flex-direction:column;gap:4px}
.kpi .k{font-size:12px;font-weight:600;color:#64748B;text-transform:uppercase;letter-spacing:.04em}
.kpi b{font-size:28px;color:#0F172A}.kpi span{font-size:13px;color:#475569}
.kpi.bad{border-color:#FECACA}.kpi.bad .k,.kpi.bad b{color:#B91C1C}
.tw{overflow-x:auto}
table.t{width:100%;border-collapse:collapse;font-size:14px}
table.t th{text-align:left;color:#64748B;font-size:12px;text-transform:uppercase;letter-spacing:.04em;padding:8px;border-bottom:1px solid #E2E8F0}
table.t td{padding:10px 8px;border-bottom:1px solid #F1F5F9;vertical-align:top}
table.t td.strong{font-weight:600}table.t td.bad{color:#B91C1C;font-weight:600}table.t td.ok{color:#166534;font-weight:600}
.pbar{display:flex;height:10px;border-radius:5px;overflow:hidden;background:#F1F5F9}.pbar span{display:block;height:10px}
.legend{display:flex;gap:16px;font-size:13px;color:#475569;margin-top:10px}.legend i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:6px}
.pill{display:inline-block;padding:3px 10px;border-radius:999px;font-size:13px;font-weight:600;white-space:nowrap}
.pill.big{padding:7px 14px;font-size:14px}
.pills{display:flex;gap:8px;flex-wrap:wrap;margin:0 0 12px}
.r-red{background:#FEE2E2;color:#991B1B}.r-orange{background:#FFEDD5;color:#9A3412}.r-grey{background:#F1F5F9;color:#334155}
.r-green{background:#DCFCE7;color:#166534}.r-light{background:#F8FAFC;color:#64748B;border:1px solid #E2E8F0}
.nhead{display:flex;align-items:center;gap:10px;flex-wrap:wrap;font-size:13px;color:#64748B;margin-bottom:8px}
.nhead i{width:12px;height:12px;border-radius:3px;display:inline-block}
.lead{font-size:15px;line-height:1.5;color:#1E293B;margin:4px 0 10px}
.chips{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:10px}.chips span{font-size:12px;padding:3px 8px;border-radius:6px;background:#EFF6FF;color:#1E40AF}
.exgrid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
@media (max-width: 900px){.exgrid,.two{grid-template-columns:1fr !important}}
.ex{background:#F8FAFC;border-radius:8px;padding:12px;font-size:14px;line-height:1.45;display:flex;flex-direction:column;gap:6px}
.ex .who{font-size:12px;font-weight:600}.orig{font-size:13px;color:#64748B}
.ghead{display:flex;justify-content:space-between;align-items:baseline;flex-wrap:wrap;gap:8px}.ghead h3{margin:0;font-size:17px}.ghead span{font-size:14px;color:#475569}
.reasons{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:10px;margin:12px 0}
.reasons div{background:#F8FAFC;border:1px solid #E2E8F0;border-radius:10px;padding:12px;display:flex;flex-direction:column;gap:4px}
.reasons b{font-size:14px}.reasons span{font-size:13px;color:#475569;line-height:1.4}
.path{display:flex;align-items:stretch;flex-wrap:wrap;gap:0}
.step{flex:1 1 240px;border-radius:12px;padding:14px;display:flex;flex-direction:column;gap:5px;font-size:14px}
.step .k{font-size:12px;font-weight:700;text-transform:uppercase;letter-spacing:.04em}.step b{font-size:19px}
.s-telegram{background:#F0F9FF;border:1px solid #BAE6FD}.s-telegram .k{color:#0369A1}
.s-x{background:#F8FAFC;border:1px solid #CBD5E1}.s-x .k{color:#111827}
.s-youtube{background:#FEF2F2;border:1px solid #FECACA}.s-youtube .k{color:#B91C1C}
.arrow{display:flex;flex-direction:column;align-items:center;justify-content:center;padding:0 10px;font-size:13px;font-weight:600;color:#475569}
.claimhead{display:flex;justify-content:space-between;gap:12px;align-items:flex-start;flex-wrap:wrap}
.claimhead .k{font-size:12px;font-weight:600;color:#64748B;text-transform:uppercase;letter-spacing:.04em}.claimhead h3{margin:4px 0;font-size:19px;line-height:1.35}
.two{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:18px;margin:8px 0 12px;font-size:14px}
.two ul{padding-left:18px;margin:6px 0}
.src{display:flex;gap:10px;align-items:flex-start;margin:8px 0;line-height:1.4}
.tag{flex:none;padding:2px 8px;border-radius:6px;font-size:12px;font-weight:600}.t-off{background:#DBEAFE;color:#1E40AF}
.t-fc{background:#EDE9FE;color:#5B21B6}.t-news{background:#F1F5F9;color:#334155}
.st-contradicts{color:#B91C1C;font-weight:600}.st-supports{color:#166534;font-weight:600}
</style>""", unsafe_allow_html=True)


def settings():
    return load_settings()


STATUS = st.empty()


def set_status(state: str, text: str = ""):
    """Badge in the top-right corner: proof that the tool is working (Running) or idle (Stopped)."""
    words = {"running": "Running", "stopped": "Stopped", "error": "Stopped – error"}[state]
    STATUS.markdown(f'<div class="runstate {state}"><span class="dot"></span>{words}{(" · " + text) if text else ""}</div>',
                    unsafe_allow_html=True)


def t_ist(s, with_date=True):
    """Time in the display time zone (DISPLAY_TIMEZONE in config.env, or this computer's)."""
    return fmt(s, with_date)


def at(h):
    h = h or ""
    return h if h.startswith("@") else "@" + h


def en_text(item: dict, key: str = "text") -> str:
    return item.get(f"{key}_en") or item.get(key) or ""


def plat_text(d: dict) -> str:
    return ", ".join(f"{PLAT.get(k, k)} {v}" for k, v in d.items())


def _nars(res):
    return [n for n in res["narratives"] if n["id"] >= 0 and not n.get("off_topic")]


LINK = st.column_config.LinkColumn


# ================================================================================================ sidebar
def run_health():
    from core.health import run_all

    set_status("running", "checking credentials")
    with st.spinner("Checking the keys and cookies in config.env..."):
        st.session_state["health"] = run_all(settings())
    set_status("stopped", "credentials checked")


def health_panel():
    """Credential check for config.env (always visible on the main page)."""
    rows = st.session_state.get("health")
    icon = {"ok": "✅", "warn": "⚠️", "fail": "❌"}
    title = "Check credentials" + (f" — {sum(r[0] == 'fail' for r in rows)} problem(s)" if rows else "")
    with st.expander(title, expanded=bool(rows) and st.session_state.get("health_open", False)):
        if st.button("Check credentials", key="hc_main"):
            run_health()
            st.session_state["health_open"] = True
            st.rerun()
        if rows:
            st.dataframe(pd.DataFrame([{"": icon[stt], "config.env": name, "Result": msg} for stt, name, msg in rows]),
                         hide_index=True, use_container_width=True, key="hc_table",
                         column_config={"Result": st.column_config.TextColumn(width="large")})


def sidebar():
    s = settings()
    st.sidebar.title("SOCMINT Detector")
    st.sidebar.caption("YouTube · X · Telegram")
    with st.sidebar.expander("Keys in config.env", expanded=not (ROOT / "config.env").exists()):
        for k, v in s.status().items():
            if isinstance(v, bool):
                st.write(("✅ " if v else "⬜ ") + k)
        if not (ROOT / "config.env").exists():
            st.warning("config.env not found. Copy config.env.example to config.env and paste your keys.")
    if st.sidebar.button("Check credentials", use_container_width=True, key="hc_side"):
        run_health()
        st.session_state["health_open"] = True
    runs = list_runs()
    if runs:
        names = [r.name for r in runs]
        pick = st.sidebar.selectbox("Open an earlier run", ["-"] + names, key="old_run")
        if pick != "-" and st.sidebar.button("Open run", use_container_width=True):
            st.session_state["result"] = load_run(runs[names.index(pick)])
            st.rerun()
    st.sidebar.divider()
    if st.sidebar.button("Clear cache", use_container_width=True,
                         help="Forget saved search results so the next run fetches everything fresh. Saved runs are kept."):
        from core import cache

        n = cache.clear()
        st.cache_data.clear()
        st.cache_resource.clear()
        st.sidebar.success(f"Cache cleared ({n} saved lookups removed).")


# ================================================================================================ input form
def input_form():
    s = settings()
    with st.form("run"):
        c1, c2 = st.columns([2, 1])
        topic = c1.text_input("Topic: keyword, hashtag, person, brand or event")
        extra = c2.text_input("Other words for the same topic (optional, comma separated)")
        c3, c4, c5 = st.columns(3)
        preset = c3.selectbox("Time range", ["Last 3 hours", "Last 24 hours", "Last 3 days", "Last 7 days", "Custom dates"], index=1)
        d_start = c3.date_input("From (custom dates)", date.today() - timedelta(days=7))
        d_end = c3.date_input("To (custom dates)", date.today())
        platforms = c4.multiselect("Platforms", ["x", "youtube", "telegram"], default=["x", "youtube", "telegram"],
                                   format_func=PLAT.get, key="form_platforms")
        default_limit = next((k for k, v in POST_LIMITS.items() if v == s.max_posts_per_platform), "No limit")
        limit = c4.selectbox("Posts per platform", list(POST_LIMITS), index=list(POST_LIMITS).index(default_limit),
                             help="'No limit' collects everything in the time range (slower; X accounts can hit rate limits).")
        misinfo_on = c5.checkbox("Misinformation check", True, help="Compare claims with official posts, fact-checks and news.")
        use_ai = c5.checkbox("Use Gemini AI", bool(s.gemini_api_key), disabled=not s.gemini_api_key,
                             help="Readable names, translation and a second opinion on claims. Add GEMINI_API_KEY to config.env.")
        media = c5.checkbox("Check key images / videos", True)
        with st.expander("More options"):
            a1, a2 = st.columns(2)
            trusted = a1.text_area("Official accounts to compare claims with (this run only, one per line)", height=90,
                                   help="Format: x:handle or telegram:channel. Permanent ones go in trusted_sources.txt.")
            seeds = a1.text_area("Telegram channels you already know (optional, one per line)", height=70)
            lookback = a2.number_input("Also look this many hours before the start (to find the true origin)", 0, 720, 0)
            transcripts = a2.checkbox("Read YouTube captions (spoken words)", False)
            copost = a2.number_input("'Posted together' window (minutes)", 0.1, 120.0, float(s.copost_window_minutes), step=0.5, format="%.1f")
            min_sig = a2.number_input("Reasons needed to flag a group of accounts", 1, 6, s.min_group_signals)
        go = st.form_submit_button("Run analysis", type="primary", use_container_width=True)
    if not go:
        return
    if not topic.strip():
        st.error("Please type a topic.")
        return
    now = datetime.now(timezone.utc)
    if preset == "Custom dates":
        start = datetime.combine(d_start, dtime(0, 0), tz()).astimezone(timezone.utc)
        end = min(now, datetime.combine(d_end + timedelta(days=1), dtime(0, 0), tz()).astimezone(timezone.utc))
    else:
        start = now - timedelta(hours={"Last 3 hours": 3, "Last 24 hours": 24, "Last 3 days": 72, "Last 7 days": 168}[preset])
        end = now
    if start >= end:
        st.error("The start must be before the end.")
        return
    rp = pipeline.RunParams(
        topic=topic.strip(), start=start, end=end, platforms=platforms, extra_terms=[t.strip() for t in extra.split(",") if t.strip()],
        max_posts=POST_LIMITS[limit], include_transcripts=transcripts, telegram_seeds=[x.strip() for x in seeds.splitlines() if x.strip()],
        lookback_hours=int(lookback), copost_window=float(copost), creation_days=s.creation_window_days, min_signals=int(min_sig),
        min_group_size=s.min_group_size, use_ai=use_ai, check_media=media, fact_check=misinfo_on,
        trusted_accounts=[x.strip() for x in trusted.splitlines() if x.strip()])
    bar = st.progress(0.0, text="Starting...")
    set_status("running", "starting")

    def prog(m, f):
        bar.progress(min(1.0, f), text=m)
        set_status("running", f"{int(min(1.0, f) * 100)}% {m[:60]}")

    try:
        res = pipeline.run(rp, settings(), prog)
    except Exception as exc:
        st.session_state["last_status"] = ("error", datetime.now(tz()).strftime("%H:%M"))
        set_status("error", st.session_state["last_status"][1])
        st.exception(exc)
        return
    st.session_state["result"] = res
    st.session_state["last_status"] = ("stopped", "finished " + datetime.now(tz()).strftime("%H:%M"))
    st.rerun()


# ================================================================================================ results
RESULT_STYLE = {  # one colour per result, the same on every screen
    "contradicted": ("Contradicted", "r-red"), "numbers_differ": ("Numbers differ", "r-orange"), "mixed": ("Sources disagree", "r-orange"),
    "no_evidence": ("No reliable report yet", "r-grey"), "supported": ("Supported", "r-green"), "opinion": ("Opinion", "r-light"),
    "not_checked": ("Not checked", "r-light"),
}
RESULT_MEANING = {
    "contradicted": "An official account or a published fact-check says this is false, or two independent sources say otherwise.",
    "numbers_differ": "The event is real, but the figures in the posts are not the official ones.",
    "mixed": "Some reliable sources support it and others contradict it.",
    "no_evidence": "No official post, fact-check or news report about it yet. Common in the first hours of an incident.",
    "supported": "Official accounts or reliable news report the same thing.",
    "opinion": "Opinions, questions or general talk - nothing to check.",
    "not_checked": "Only the biggest narratives are checked per run.",
}
PCOL = {"x": "#111827", "telegram": "#229ED9", "youtube": "#DC2626"}
NCOL = ["#2563EB", "#EA580C", "#0D9488", "#7C3AED", "#DB2777", "#0891B2", "#65A30D", "#B45309", "#4F46E5", "#BE123C", "#0F766E", "#A16207"]


def esc(s) -> str:
    return html.escape(str(s if s is not None else ""))


def H(markup: str):
    st.markdown(markup, unsafe_allow_html=True)


def pill(result: str) -> str:
    name, cls = RESULT_STYLE.get(result, (result, "r-light"))
    return f'<span class="pill {cls}">{esc(name)}</span>'


def plat_bar(d: dict) -> str:
    total = sum(d.values()) or 1
    segs = "".join(f'<span style="width:{100 * v / total:.1f}%;background:{PCOL.get(k, "#64748B")}"></span>' for k, v in d.items() if v)
    return f'<div class="pbar">{segs}</div>'


def plat_legend() -> str:
    return ('<div class="legend">' + "".join(f'<span><i style="background:{PCOL[k]}"></i>{PLAT[k]}</span>' for k in ("x", "telegram", "youtube"))
            + "</div>")


def lnk(url, text="open") -> str:
    return f'<a href="{esc(url)}" target="_blank" rel="noopener">{esc(text)}</a>' if url else ""


def intro(text: str):
    H(f'<p class="intro">{esc(text)}</p>')


def _claims(res):
    return (res.get("misinformation") or {}).get("claims", [])


def _claim_of(res):
    return {c["narrative_id"]: c for c in _claims(res)}


def _ncolor(res):
    return {n["id"]: NCOL[i % len(NCOL)] for i, n in enumerate(_nars(res))}


def show_results(res: dict):
    m = res["meta"]
    H(f'<div class="runline"><b>{esc(m["topic"])}</b> · {esc(t_ist(m["start"]))} → {esc(t_ist(m["end"]))} · '
      f'{esc(", ".join(PLAT.get(p, p) for p in m["platforms"]))}</div>')
    tabs = st.tabs(["Overview", "Posts", "Narratives", "Coordinated accounts", "Origin & spread", "Misinformation", "Export"])
    for tab, fn in zip(tabs, (overview_tab, posts_tab, narratives_tab, accounts_tab, origins_tab, misinfo_tab, export_tab)):
        with tab:
            fn(res)


# ------------------------------------------------------------------------------------------------ overview
def _findings(res) -> list[str]:
    out = []
    nars = _nars(res)
    claims = _claim_of(res)
    if nars:
        n = nars[0]
        c = claims.get(n["id"])
        line = f"The biggest story: <b>“{esc(n['label'])}”</b> ({n['size']} posts)."
        if c and c["result"] in ("contradicted", "numbers_differ", "mixed", "supported"):
            line += f" {esc(c.get('explanation', ''))}"
        out.append(line)
    if res["origins"] and nars:
        o = next((o for o in res["origins"] if o["narrative_id"] == nars[0]["id"]), None)
        if o:
            e = o["earliest_observed"]
            path = o["platform_path"]
            steps = ", then ".join(f"{PLAT.get(s['platform'], s['platform'])} {_lag(s['lag_minutes'])} later" for s in path[1:])
            out.append(f"It started on {PLAT.get(e['platform'], e['platform'])} ({esc(at(e['account']))}) at {esc(t_ist(e['time'], False))}"
                       + (f" and reached {esc(steps)}." if steps else "."))
    groups = [g for g in res["coordination"]["groups"] if g["status"] == "coordinated"]
    if groups:
        g = groups[0]
        out.append(f"{len(groups)} group(s) of accounts appear to act together. The largest has {g['size']} accounts: "
                   f"{esc(g['reasons'][0].split('Example')[0].strip())}")
    else:
        out.append("No groups of accounts acting together were found.")
    return out


def _lag(minutes: int) -> str:
    return f"{minutes} min" if minutes < 120 else f"{minutes // 60} h"


def overview_tab(res):
    nars = _nars(res)
    groups = [g for g in res["coordination"]["groups"] if g["status"] == "coordinated"]
    claims = _claims(res)
    bad = [c for c in claims if c["result"] in ("contradicted", "numbers_differ", "mixed")]
    per_plat = " · ".join(f"{PLAT.get(c['platform'])} {c['kept']}" for c in res.get("platform_counts", []) if c.get("kept"))
    top_o = next((o for o in res["origins"] if nars and o["narrative_id"] == nars[0]["id"]), None)
    started = PLAT.get(top_o["earliest_observed"]["platform"], "-") if top_o else "-"
    started_sub = (f"{t_ist(top_o['earliest_observed']['time'], False)}"
                   + (f" → {PLAT.get(top_o['platform_path'][1]['platform'])} in {_lag(top_o['platform_path'][1]['lag_minutes'])}"
                      if top_o and len(top_o["platform_path"]) > 1 else "")) if top_o else "no data"
    accs = sum(g["size"] for g in groups)
    H(f'''<div class="kpis">
<div class="kpi"><span class="k">Posts</span><b>{len(res["posts"]):,}</b><span>{esc(per_plat) or "-"}</span></div>
<div class="kpi"><span class="k">Narratives</span><b>{len(nars)}</b><span>What people are saying, grouped</span></div>
<div class="kpi"><span class="k">Coordinated groups</span><b>{len(groups)}</b><span>{accs} accounts acting together</span></div>
<div class="kpi"><span class="k">Main story started</span><b>{esc(started)}</b><span>{esc(started_sub)}</span></div>
<div class="kpi {"bad" if bad else ""}"><span class="k">Claims not matching sources</span><b>{len(bad)}</b><span>of {len([c for c in claims if c["result"] not in ("opinion", "not_checked")])} claims checked</span></div>
</div>''')
    H('<div class="card"><h3>What we found</h3><ul>' + "".join(f"<li>{x}</li>" for x in _findings(res)) + "</ul></div>")
    if nars:
        orig = {o["narrative_id"]: o for o in res["origins"]}
        cl = _claim_of(res)
        rows = "".join(
            f'<tr><td class="strong">{esc(n["label"])}</td><td>{n["size"]}</td><td style="width:220px">{plat_bar(n["platforms"])}</td>'
            f'<td>{esc(PLAT.get(orig.get(n["id"], {}).get("earliest_observed", {}).get("platform"), ""))} · '
            f'{esc(t_ist(n["first_seen"], False))}</td><td>{pill(cl[n["id"]]["result"]) if n["id"] in cl else ""}</td></tr>'
            for n in nars)
        H(f'''<div class="card"><h3>Narratives at a glance</h3><div class="tw"><table class="t">
<thead><tr><th>Narrative</th><th>Posts</th><th>Platforms</th><th>Started on</th><th>Check result</th></tr></thead>
<tbody>{rows}</tbody></table></div>{plat_legend()}</div>''')
    with st.expander("Collection details"):
        rel = res.get("relevance", {})
        if rel:
            dropped = ", ".join(f"{v} {k}" for k, v in rel.get("dropped", {}).items()) or "none"
            st.write(f"Collected {rel.get('collected', 0)} posts, kept {rel.get('kept', 0)} about the topic. Left out: {dropped}.")
        for col in res["collectors"]:
            icon = {"ok": "✅", "partial": "⚠️", "failed": "❌", "skipped": "⬜"}.get(col["status"], "•")
            st.markdown(f"**{icon} {PLAT.get(col['platform'], col['platform'])}** — {col['posts']} collected, "
                        f"{col.get('kept', '?')} kept — via {col.get('method') or '-'}")
            for w in col["warnings"][:5]:
                st.caption("• " + w)
        for w in res.get("warnings", []):
            st.caption("• " + w)
        if res.get("_posts") and st.button("Re-run the analysis on these posts (no new collection)", key="reanalyse"):
            bar = st.progress(0.0, text="Re-analysing...")

            def prog(m_, f):
                bar.progress(min(1.0, f), text=m_)
                set_status("running", f"{int(min(1.0, f) * 100)}% {m_[:60]}")
            st.session_state["result"] = pipeline.reanalyse(res, settings(), prog)
            st.session_state["last_status"] = ("stopped", "finished " + datetime.now(tz()).strftime("%H:%M"))
            st.rerun()


# ------------------------------------------------------------------------------------------------ posts
def _official_handles(res) -> set:
    return {a.split(":", 1)[-1].lower() for a in (res.get("trusted") or {}).get("accounts", [])}


BADGE = {"government": "✔ government", "business": "✔ organisation", "telegram": "✔ verified", "blue": "paid ✔", "legacy": "✔"}


def posts_tab(res):
    intro("Every post about the topic in the time range. Text is shown in English; switch on 'Show original' for the original language.")
    if not res["posts"]:
        st.info("No posts.")
        return
    labels = {n["id"]: n["label"] for n in res["narratives"]}
    off = _official_handles(res)
    df = pd.DataFrame(res["posts"])
    out = pd.DataFrame({
        "Time": df["timestamp"].map(t_ist),
        "Platform": df["platform"].map(PLAT),
        "Account": df["author_handle"].map(at),
        "Official": df.apply(lambda r: "official" if (r["author_handle"] or "").lower() in off else
                             BADGE.get((r["extra"] or {}).get("verified_type"), ""), axis=1),
        "Post (English)": df.apply(lambda r: ((r["extra"] or {}).get("text_en") or r["text"])[:400], axis=1),
        "Original": df.apply(lambda r: r["text"][:400] if (r["extra"] or {}).get("text_en") else "", axis=1),
        "Photo": df["media"].apply(lambda ms: next((m["url"] for m in ms if m["type"] in ("photo", "thumbnail") and m["url"].startswith("http")), None)),
        "Video": df["media"].apply(lambda ms: next((m["url"] for m in ms if m["type"] == "video"), None)),
        "Likes": df["likes"], "Shares": df["shares"], "Replies": df["replies"], "Views": df["views"],
        "Narrative": df["narrative_id"].map(labels).fillna(""),
        "Link": df["url"],
    })
    c1, c2, c3 = st.columns([1, 2, 2])
    allp = sorted(out["Platform"].dropna().unique())
    plats = c1.multiselect("Platform", allp, default=allp, key="posts_platform")
    nsel = c2.multiselect("Narrative", [n["label"] for n in _nars(res)], key="posts_narrative")
    q = c3.text_input("Search text or account", key="posts_search")
    if not st.toggle("Show original language", key="posts_orig"):
        out = out.drop(columns=["Original"])
    if not out["Official"].any():
        out = out.drop(columns=["Official"])
    v = out[out["Platform"].isin(plats)]
    if nsel:
        v = v[v["Narrative"].isin(nsel)]
    if q:
        v = v[v["Post (English)"].str.contains(q, case=False, na=False) | v["Account"].str.contains(q, case=False, na=False)]
    st.caption(f"{len(v):,} posts")
    st.dataframe(v, hide_index=True, use_container_width=True, height=620,
                 column_config={"Link": LINK("Link", display_text="open"), "Video": LINK("Video", display_text="video"),
                                "Photo": st.column_config.ImageColumn("Photo"),
                                "Post (English)": st.column_config.TextColumn(width="large")})


# ------------------------------------------------------------------------------------------------ narratives
def narratives_tab(res):
    intro("A narrative is a group of posts saying the same thing, even in different words or languages. Biggest first.")
    nars = _nars(res)
    if not nars:
        st.info("No narratives found.")
        return
    color = _ncolor(res)
    labels = {n["id"]: n["label"][:45] for n in res["narratives"]}
    ts = pd.DataFrame(res["timeseries"])
    if not ts.empty:
        ts = ts[ts["narrative"].isin([n["id"] for n in nars])]
        ts["Narrative"] = ts["narrative"].map(labels)
        ts["time"] = pd.to_datetime(ts["bucket"]).dt.tz_convert(tz())
        ts["Platform"] = ts["platform"].map(PLAT)
        cmap = {labels[i]: c for i, c in color.items()}
        c1, c2 = st.columns(2)
        fig = px.bar(ts.groupby(["time", "Narrative"], as_index=False)["count"].sum(), x="time", y="count", color="Narrative",
                     color_discrete_map=cmap, labels={"count": "posts", "time": f"time ({tz_label()})"}, title="Posts over time")
        fig.update_layout(height=340, showlegend=False, margin=dict(t=40, b=10), plot_bgcolor="#FFFFFF")
        c1.plotly_chart(fig, use_container_width=True)
        fig2 = px.bar(ts.groupby(["Narrative", "Platform"], as_index=False)["count"].sum(), y="Narrative", x="count", color="Platform",
                      orientation="h", color_discrete_map=PCOLORS, labels={"count": "posts"}, title="Per platform")
        fig2.update_layout(height=340, yaxis={"categoryorder": "total ascending", "title": None}, margin=dict(t=40), legend=dict(title=None),
                           plot_bgcolor="#FFFFFF")
        c2.plotly_chart(fig2, use_container_width=True)
    cl = _claim_of(res)
    show_o = st.toggle("Show original language", key="nar_orig")
    for n in nars:
        c = cl.get(n["id"])
        badge = f" — {RESULT_STYLE[c['result']][0]}" if c and c["result"] in RESULT_STYLE else ""
        with st.expander(f"{n['label']}  ·  {n['size']} posts{badge}", expanded=(n is nars[0])):
            H(f'<div class="nhead"><i style="background:{color[n["id"]]}"></i><span>{n["size"]} posts · {n["accounts"]} accounts · '
              f'{esc(plat_text(n["platforms"]))} · first seen {esc(t_ist(n["first_seen"]))}</span>'
              f'{pill(c["result"]) if c else ""}</div>')
            if n.get("description"):
                H(f'<p class="lead">{esc(n["description"])}</p>')
            if n.get("keywords"):
                H('<div class="chips">' + "".join(f"<span>{esc(k)}</span>" for k in n["keywords"][:8]) + "</div>")
            boxes = []
            for r in n["representative"][:4]:
                orig = (f'<div class="orig">Original{(" (" + esc(r.get("lang_name")) + ")") if r.get("lang_name") else ""}: {esc((r.get("text") or "")[:300])}</div>'
                        if show_o and r.get("text_en") else "")
                boxes.append(f'<div class="ex"><span class="who" style="color:{PCOL.get(r["platform"], "#111")}">'
                             f'{PLAT.get(r["platform"], r["platform"])} · {esc(at(r["author"]))}</span>{esc(en_text(r)[:300])}{orig}'
                             f'<span class="small">{lnk(r["url"], "open post")}</span></div>')
            H('<div class="exgrid">' + "".join(boxes) + "</div>")
    with st.expander("Merge or rename narratives"):
        ids = st.multiselect("Narratives to merge (the first keeps its number)", [n["id"] for n in nars],
                             format_func=lambda i: labels[i], key="merge_ids")
        new_label = st.text_input("New name", key="merge_name")
        if st.button("Apply", key="merge_apply") and ids:
            if len(ids) == 1:
                next(n for n in res["narratives"] if n["id"] == ids[0])["label"] = new_label or labels[ids[0]]
            else:
                narr.merge_narratives(res, res["_posts"], ids, new_label)
            pipeline.refresh_after_edit(res)
            st.rerun()


# ------------------------------------------------------------------------------------------------ coordinated accounts
REASON_TITLES = [("same or almost the same text", "Same text"), ("near-identical", "Same text"), ("within", "Posted together"),
                 ("same link", "Same link"), ("created", "Created together"), ("profile photo", "Same profile photo"),
                 ("same image", "Same image"), ("same picture", "Same image"), ("repost", "Boost each other"),
                 ("retweet", "Boost each other"), ("forward", "Boost each other"), ("amplif", "Boost each other"), ("quote", "Boost each other"), ("cross-platform", "Across platforms"), ("spans", "Across platforms")]


def _reason_title(text: str) -> str:
    t = text.lower()
    return next((title for k, title in REASON_TITLES if k in t), "Shared behaviour")


def _group_table(g, res, key):
    posts_by = {}
    for p in res["posts"]:
        posts_by.setdefault(p["account_key"], []).append(p)
    rows = []
    for a in g["accounts"]:
        ps = sorted(posts_by.get(a["key"], []), key=lambda p: p["timestamp"])
        row = {"Account": at(a.get("handle")), "Platform": PLAT.get(a.get("platform"), a.get("platform")),
               "Created": (t_ist(a.get("created")) or "?")[:11] + (" (est.)" if a.get("created_is_estimate") else ""),
               "Followers": a.get("followers"), "Posts": len(ps) or a.get("posts"), "Profile": a.get("profile_url")}
        for i in range(3):
            row[f"Post {i + 1}"] = ps[i]["url"] if len(ps) > i else None
        rows.append(row)
    cfg = {"Profile": LINK("Profile", display_text="profile")}
    cfg.update({f"Post {i + 1}": LINK(f"Post {i + 1}", display_text="open") for i in range(3)})
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True, key=key, column_config=cfg)


def accounts_tab(res):
    intro("Groups of accounts that appear to act together. A group is shown only when its accounts share at least two "
          "different reasons. These are leads to review, not proof.")
    groups = [g for g in res["coordination"].get("groups", []) if g["status"] == "coordinated"]
    if not groups:
        st.info("No groups of accounts acting together were found. This does not prove there are none.")
    keys_n = {}
    for p in res["posts"]:
        keys_n.setdefault(p["account_key"], []).append(p["narrative_id"])
    labels = {n["id"]: n["label"] for n in res["narratives"]}
    for g in groups:
        ns = [nid for a in g["accounts"] for nid in keys_n.get(a["key"], [])]
        top = max(set(ns), key=ns.count) if ns else None
        with st.container(border=True):
            H(f'<div class="ghead"><h3>Group {g["id"]} · {g["size"]} accounts</h3><span>{esc(plat_text(g["platforms"]))}'
              + (f' · pushed “{esc(labels.get(top, ""))}”' if top is not None and top >= 0 else "") + "</span></div>")
            H('<div class="reasons">' + "".join(f'<div><b>{esc(_reason_title(r))}</b><span>{esc(r)}</span></div>' for r in g["reasons"])
              + "</div>")
            _group_table(g, res, key=f"grp{res['meta']['run_id']}{g['id']}")
    if res["coordination"].get("graph", {}).get("nodes"):
        with st.expander("Who is linked to whom (click an account to open it)"):
            components.html(graph_html(res["coordination"]["graph"]), height=720, scrolling=True)


# ------------------------------------------------------------------------------------------------ origins
def origins_tab(res):
    intro("Where each narrative started: the first post and accounts we found, and how it moved between platforms. "
          "“First seen” is the earliest collected post; the true first post may be deleted, private or older.")
    off = {n["id"] for n in res["narratives"] if n.get("off_topic")}
    origins = [o for o in res["origins"] if o["narrative_id"] >= 0 and o["narrative_id"] not in off]
    if not origins:
        st.info("Nothing to trace.")
        return
    pick = st.selectbox("Narrative", range(len(origins)), format_func=lambda i: origins[i]["label"], key="origin_pick")
    o = origins[pick]
    cards = []
    for i, s_ in enumerate(o["platform_path"]):
        if i:
            cards.append(f'<div class="arrow">+{_lag(s_["lag_minutes"])}<svg width="40" height="14" viewBox="0 0 40 14" aria-hidden="true">'
                         '<path d="M0 7h36M30 1l6 6-6 6" stroke="#64748B" stroke-width="2" fill="none"/></svg></div>')
        word = "Started on" if i == 0 else "Reached"
        txt = en_text(o["earliest_observed"])[:160] if i == 0 else ""
        cards.append(f'<div class="step s-{s_["platform"]}"><span class="k">{i + 1} · {word} {PLAT.get(s_["platform"], s_["platform"])}</span>'
                     f'<b>{esc(t_ist(s_.get("first_seen")))}</b><span>{esc(at(s_["account"]))}</span>'
                     + (f'<span class="muted">“{esc(txt)}”</span>' if txt else "") + f'{lnk(s_.get("url"), "open first post")}</div>')
    H('<div class="card"><h3>How it spread</h3><div class="path">' + "".join(cards) + "</div></div>")
    sub = [p for p in res["posts"] if p["narrative_id"] == o["narrative_id"]]
    if len(sub) >= 3:
        d = pd.DataFrame([{"time": p["timestamp"], "Platform": PLAT.get(p["platform"], p["platform"])} for p in sub])
        d["time"] = pd.to_datetime(d["time"]).dt.tz_convert(tz())
        d = d.sort_values("time")
        d["posts so far"] = d.groupby("Platform").cumcount() + 1
        fig = px.line(d, x="time", y="posts so far", color="Platform", color_discrete_map=PCOLORS, line_shape="hv",
                      labels={"time": f"time ({tz_label()})"}, title="Posts so far, per platform")
        fig.update_layout(height=260, margin=dict(t=40, b=10), legend=dict(orientation="h", y=1.15, title=None), plot_bgcolor="#FFFFFF")
        st.plotly_chart(fig, use_container_width=True, key=f"spread{res['meta']['run_id']}{o['narrative_id']}")
    for note in o.get("notes", []):
        st.caption("⚠️ " + note)
    H("<h3 class='sec'>First accounts that pushed it</h3>")
    st.dataframe(pd.DataFrame([{"#": i + 1, "Time": t_ist(p["time"]), "Platform": PLAT.get(p["platform"], p["platform"]),
                                "Account": at(p["account"]), "Post (English)": en_text(p)[:200], "Link": p["url"]}
                               for i, p in enumerate(o["first_pushers"])]),
                 hide_index=True, use_container_width=True, column_config={"Link": LINK("Link", display_text="open")},
                 key=f"fp{res['meta']['run_id']}{o['narrative_id']}")


# ------------------------------------------------------------------------------------------------ misinformation
def misinfo_tab(res):
    intro("Each narrative's main claim is compared with official accounts, published fact-checks and reliable news. "
          "The writing style is never used. Results are leads - always open the sources.")
    claims = _claims(res)
    if not claims:
        st.info("The misinformation check did not run (switch it on in the form) or there were no narratives.")
        return
    counts = {}
    for c in claims:
        counts[c["result"]] = counts.get(c["result"], 0) + 1
    order = ["contradicted", "numbers_differ", "mixed", "no_evidence", "supported", "opinion", "not_checked"]
    H('<div class="pills">' + "".join(f'<span class="pill big {RESULT_STYLE[r][1]}" title="{esc(RESULT_MEANING[r])}">'
                                      f'{RESULT_STYLE[r][0]} · {counts[r]}</span>' for r in order if counts.get(r)) + "</div>")
    with st.expander("What each result means"):
        H('<table class="t">' + "".join(f"<tr><td>{pill(r)}</td><td>{esc(RESULT_MEANING[r])}</td></tr>" for r in order) + "</table>")
    for c in claims:
        if c["result"] in ("opinion", "not_checked"):
            continue
        name = RESULT_STYLE[c["result"]][0]
        with st.expander(f"{name}  —  “{c['claim'][:110]}”", expanded=c["result"] in ("contradicted", "numbers_differ")):
            fp = c.get("first_post") or {}
            H(f'''<div class="claimhead"><div><span class="k">Claim</span><h3>“{esc(c["claim"])}”</h3>
<span class="muted">{c.get("posts_total", 0)} posts · {c.get("accounts_total", 0)} accounts · first posted by {esc(at(fp.get("account")))}
({esc(PLAT.get(fp.get("platform"), ""))}) at {esc(t_ist(fp.get("time")))}</span></div>{pill(c["result"])}</div>
<p class="lead">{esc(c.get("explanation", ""))}</p>''')
            left, right = [], []
            if c.get("numbers"):
                rows = "".join(f'<tr><td class="{"bad" if x["status"] == "differs" else "ok"}">{esc(x["detail"])}</td>'
                               f'<td>{esc(x["sources_say"])} {lnk(x.get("url"))}</td></tr>' for x in c["numbers"])
                left.append(f'<b>Numbers compared</b><table class="t"><thead><tr><th>Posts say</th><th>Official / news figure</th></tr></thead>'
                            f'<tbody>{rows}</tbody></table>')
            if c.get("fact_checks"):
                left.append("<b>Published fact-checks</b><ul>" + "".join(
                    f'<li>{lnk(f["url"], f["publisher"])}: <b>{esc(f["rating"])}</b> — {esc(f["title"][:150])}</li>' for f in c["fact_checks"]) + "</ul>")
            if c.get("evidence"):
                tag = {"official": "t-off", "fact-check": "t-fc"}
                right.append("<b>What sources say</b>" + "".join(
                    f'<div class="src"><span class="tag {tag.get(e["kind"], "t-news")}">{esc(e["kind"])}</span><span>{esc(e["source"])}: '
                    f'“{esc(e["title"][:180])}” {lnk(e["url"])}'
                    + (f' <span class="st-{e["stance"]}">· {esc(e["stance"])}</span>' if e["stance"] != "related" else "") + "</span></div>"
                    for e in c["evidence"]))
            else:
                right.append('<b>What sources say</b><p class="muted">No official post, fact-check or news report found yet.</p>')
            extra = []
            if c.get("ahead_of_sources"):
                extra.append(esc(c["ahead_of_sources"]))
            if c.get("crowd"):
                extra.append(esc(c["crowd"]))
            H(f'<div class="two"><div>{"".join(left) or "<b>Numbers compared</b><p class=muted>No figures to compare.</p>"}</div>'
              f'<div>{"".join(right)}</div></div>' + (f'<p class="muted">{" · ".join(extra)}</p>' if extra else ""))
            H(f"<b>Posts spreading this claim (first {len(c['posts'])} of {c.get('posts_total', 0)})</b>")
            st.dataframe(pd.DataFrame([{"Time": t_ist(p["time"]), "Platform": PLAT.get(p["platform"], p["platform"]),
                                        "Account": at(p["account"]), "Post (English)": p["text"][:200], "Link": p["url"]} for p in c["posts"]]),
                         hide_index=True, use_container_width=True, column_config={"Link": LINK("Link", display_text="open")},
                         key=f"cp{res['meta']['run_id']}{c['narrative_id']}")
    imgs = [i for i in res.get("images", []) if i.get("notes") or i.get("fact_checks")]
    media = [m for m in res.get("media", []) if m.get("level") == "high"]
    if imgs or media:
        H("<h3 class='sec'>Images and videos</h3>")
        for it in imgs + media:
            c1, c2 = st.columns([1, 3])
            img = it.get("image", "")
            if img.startswith("http") or (img and Path(img).exists()):
                try:
                    c1.image(img, use_container_width=True)
                except Exception:
                    pass
            notes = it.get("notes") or [it.get("verdict", "")] + ([it["summary"]] if it.get("summary") else [])
            c2.markdown("\n".join(f"- {x}" for x in notes if x))
            c2.markdown(f"{at(it.get('account'))} · [post]({it.get('post_url')}) · Find the original: "
                        + " · ".join(f"[{k}]({v})" for k, v in (it.get("reverse_search") or {}).items()))


# ------------------------------------------------------------------------------------------------ export
def _export_tables(res: dict) -> dict:
    nar = {n["id"]: n for n in res["narratives"]}
    in_group = {a["key"]: g["id"] for g in res["coordination"].get("groups", []) if g["status"] == "coordinated" for a in g["accounts"]}
    mis = _claim_of(res)
    posts = []
    for p in res["posts"]:
        e = p.get("extra") or {}
        posts.append({
            "time_local": t_ist(p["timestamp"]), "time_utc": p["timestamp"], "platform": PLAT.get(p["platform"], p["platform"]),
            "account": at(p["author_handle"]), "text_english": e.get("text_en") or p["text"],
            "text_original": p["text"] if e.get("text_en") else "", "language": e.get("lang_name", ""),
            "likes": p.get("likes"), "shares": p.get("shares"), "replies": p.get("replies"), "views": p.get("views"),
            "narrative": nar.get(p["narrative_id"], {}).get("label", ""),
            "check_result": RESULT_STYLE.get(mis.get(p["narrative_id"], {}).get("result"), ("",))[0],
            "coordinated_group": in_group.get(p["account_key"], ""),
            "photos": " | ".join(m["url"] for m in p.get("media", []) if m["type"] in ("photo", "thumbnail") and m["url"].startswith("http")),
            "videos": " | ".join(m["url"] for m in p.get("media", []) if m["type"] == "video"),
            "link": p["url"], "_platform": p["platform"], "_narrative_id": p["narrative_id"]})
    nars = [{"narrative": n["label"], "summary": n.get("description", ""), "posts": n["size"], "accounts": n["accounts"],
             "platforms": plat_text(n["platforms"]), "first_seen": t_ist(n["first_seen"]), "last_seen": t_ist(n.get("last_seen")),
             "keywords": ", ".join(n.get("keywords", [])),
             "check_result": RESULT_STYLE.get(mis.get(n["id"], {}).get("result"), ("",))[0],
             "example_posts": " | ".join(r["url"] for r in n.get("representative", [])),
             "_narrative_id": n["id"], "_platforms": list(n["platforms"])} for n in _nars(res)]
    keys_n = {}
    posts_by = {}
    for p in res["posts"]:
        keys_n.setdefault(p["account_key"], set()).add(p["narrative_id"])
        posts_by.setdefault(p["account_key"], []).append(p["url"])
    groups, accounts = [], []
    for g in res["coordination"].get("groups", []):
        if g["status"] != "coordinated":
            continue
        gn = sorted({x for a in g["accounts"] for x in keys_n.get(a["key"], set()) if x >= 0})
        groups.append({"group": g["id"], "accounts": g["size"], "platforms": plat_text(g["platforms"]),
                       "why": " | ".join(g["reasons"]), "narratives": " | ".join(nar.get(x, {}).get("label", "") for x in gn),
                       "account_list": ", ".join(at(a.get("handle")) for a in g["accounts"]),
                       "_platforms": list(g["platforms"]), "_narrative_ids": gn})
        for a in g["accounts"]:
            accounts.append({"group": g["id"], "account": at(a.get("handle")), "platform": PLAT.get(a.get("platform"), a.get("platform")),
                             "created": a.get("created") or "", "followers": a.get("followers"), "profile": a.get("profile_url", ""),
                             "post_links": " | ".join(posts_by.get(a["key"], [])), "why_group": " | ".join(g["reasons"]),
                             "_platform": a.get("platform"), "_narrative_ids": sorted(keys_n.get(a["key"], set()))})
    origins = []
    for o in res["origins"]:
        e = o["earliest_observed"]
        origins.append({"narrative": o["label"], "first_seen_platform": PLAT.get(e["platform"], e["platform"]), "first_seen_by": at(e["account"]),
                        "first_seen": t_ist(e["time"]), "first_post": e["url"],
                        "spread": " -> ".join(f"{PLAT.get(s['platform'], s['platform'])} (+{s['lag_minutes']} min)" for s in o["platform_path"]),
                        "first_accounts": " | ".join(f"{at(p['account'])} {p['url']}" for p in o["first_pushers"]),
                        "_narrative_id": o["narrative_id"], "_platforms": [s["platform"] for s in o["platform_path"]]})
    claims = [dict(r, _narrative_id=c["narrative_id"], _result=c["result"]) for r, c in zip(claim_rows(res), _claims(res))]
    return {"Posts": posts, "Narratives": nars, "Coordinated groups": groups, "Coordinated accounts": accounts,
            "Origin & spread": origins, "Misinformation claims": claims}


EXPORT_HELP = {
    "Posts": "every post: text (English + original), media, engagement, narrative, link",
    "Narratives": "one row per narrative: summary, size, platforms, first seen, check result",
    "Coordinated groups": "one row per group: why it was flagged, its accounts",
    "Coordinated accounts": "one row per account in a group: profile and post links",
    "Origin & spread": "first post, first accounts and the platform path of each narrative",
    "Misinformation claims": "each claim: result, why, sources, numbers, posts spreading it",
}


def _filter_rows(name, rows, plats, nids, results):
    out = []
    for r in rows:
        rp = r.get("_platform")
        rps = r.get("_platforms")
        if plats is not None:
            if rp is not None and rp not in plats:
                continue
            if rps is not None and not set(rps) & set(plats):
                continue
        if nids:
            if "_narrative_id" in r and r["_narrative_id"] not in nids:
                continue
            if "_narrative_ids" in r and not set(r["_narrative_ids"]) & set(nids):
                continue
        if results and name == "Misinformation claims" and r.get("_result") not in results:
            continue
        out.append({k: v for k, v in r.items() if not k.startswith("_")})
    return out


def export_tab(res):
    intro("Download only what you need: pick the parts, filter them, choose a format.")
    d = Path(res["meta"].get("run_dir", ""))
    rid = res["meta"]["run_id"]
    tables = _export_tables(res)
    with st.container(border=True):
        H("<b>1. What to download</b>")
        cols = st.columns(3)
        chosen = [name for i, name in enumerate(tables)
                  if cols[i % 3].checkbox(f"{name} ({len(tables[name])})", value=(name == "Posts"), key=f"exp_{i}", help=EXPORT_HELP[name])]
        H("<b>2. Filters</b> <span class='muted'>(apply to every part that has them)</span>")
        f1, f2, f3 = st.columns(3)
        allp = [p for p in ("x", "telegram", "youtube") if p in res["meta"]["platforms"]] or ["x", "telegram", "youtube"]
        plats = f1.multiselect("Platforms", allp, default=allp, format_func=PLAT.get, key="exp_plat")
        nar_names = {n["id"]: n["label"] for n in _nars(res)}
        nids = f2.multiselect("Narratives (empty = all)", list(nar_names), format_func=nar_names.get, key="exp_nar")
        results = f3.multiselect("Claim result (empty = all)", list(RESULT_STYLE), format_func=lambda r: RESULT_STYLE[r][0], key="exp_res")
        H("<b>3. Format</b>")
        fmt = st.radio("Format", ["CSV (Excel)", "JSON"], horizontal=True, key="exp_fmt", label_visibility="collapsed")
        data = {name: _filter_rows(name, tables[name], plats, nids, results) for name in chosen}
        if chosen:
            st.caption(" · ".join(f"{k}: {len(v)} rows" for k, v in data.items()))
        ext = "csv" if fmt.startswith("CSV") else "json"

        def enc(rows):
            if ext == "csv":
                return pd.DataFrame(rows).to_csv(index=False).encode("utf-8-sig")
            return json.dumps(rows, ensure_ascii=False, indent=1, default=str).encode("utf-8")
        fname = lambda name: f"{rid}_{name.lower().replace(' & ', '_').replace(' ', '_')}.{ext}"
        if len(chosen) == 1:
            st.download_button(f"⬇ Download {chosen[0]} ({ext.upper()})", enc(data[chosen[0]]), file_name=fname(chosen[0]),
                               type="primary", key="dl_one", use_container_width=True)
        elif chosen:
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
                for name, rows in data.items():
                    z.writestr(fname(name), enc(rows))
            st.download_button(f"⬇ Download {len(chosen)} parts as ZIP ({ext.upper()} files)", buf.getvalue(),
                               file_name=f"{rid}_export_{ext}.zip", mime="application/zip", type="primary", key="dl_sel",
                               use_container_width=True)
        else:
            st.info("Tick at least one part to download.")
    c1, c2 = st.columns(2)
    if (d / "report.html").exists():
        c1.download_button("⬇ HTML report (everything on one page, to share)", (d / "report.html").read_bytes(),
                           file_name=f"{rid}_report.html", mime="text/html", use_container_width=True, key="dl_html")
    if d.exists():
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for f in d.iterdir():
                if f.is_file():
                    z.write(f, f.name)
        c2.download_button("⬇ Everything (all CSV + JSON + HTML)", buf.getvalue(), file_name=f"{rid}_all.zip",
                           mime="application/zip", use_container_width=True, key="dl_zip")
    st.caption(f"All files are also saved in: {d}")


def main():
    stt, txt = st.session_state.get("last_status", ("stopped", ""))
    set_status(stt, txt)
    sidebar()
    health_panel()
    input_form()
    if "result" in st.session_state:
        show_results(st.session_state["result"])
    else:
        st.info("Type a topic and press **Run analysis**. Results appear below on this page.")


main()