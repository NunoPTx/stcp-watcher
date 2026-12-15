"""Render a daily report dict into a self-contained HTML page (no JS, no external files)
and rebuild archive/index.html from every data/YYYY-MM-DD.json."""
import json
import re
from html import escape
from pathlib import Path

CSS = """
:root{--bg:#fff;--fg:#1a1a1a;--mute:#666;--card:#f3f3f3;--line:#e2e2e2;--ok:#257de0;--part:#f2a600;--warn-bg:#fdf0d8;--warn-fg:#6b4300}
@media (prefers-color-scheme:dark){:root{--bg:#191919;--fg:#efefef;--mute:#9c9c9c;--card:#262626;--line:#383838;--ok:#338ced;--part:#d28e05;--warn-bg:#3a2e12;--warn-fg:#f2d59a}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
main{max-width:780px;margin:0 auto;padding:24px 16px 48px}h1{font-size:22px;font-weight:500;margin:0 0 4px}
.sub,.cap{color:var(--mute);font-size:13px}a{color:var(--ok)}
.warn{background:var(--warn-bg);color:var(--warn-fg);border-radius:8px;padding:10px 14px;margin:14px 0;font-size:14px}
.m{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:12px;margin:16px 0}
.m div{background:var(--card);border-radius:8px;padding:12px 14px}.m span{display:block;font-size:13px;color:var(--mute)}
.m b{font-size:22px;font-weight:500;font-variant-numeric:tabular-nums}
.lg{display:flex;flex-wrap:wrap;gap:16px;font-size:12px;color:var(--mute);margin:0 0 10px}
.lg i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:5px}
.r{display:grid;grid-template-columns:40px minmax(0,1fr) 110px;align-items:center;gap:8px;height:20px;font-size:12px;font-variant-numeric:tabular-nums}
.r .l{color:var(--mute);text-align:right}.r .n{color:var(--mute);white-space:nowrap}
.bar{display:flex;height:12px;border-radius:3px;overflow:hidden;background:var(--card);border:.5px solid var(--line)}
table{border-collapse:collapse;width:100%;font-size:14px;font-variant-numeric:tabular-nums}
th,td{text-align:right;padding:6px 8px;border-bottom:1px solid var(--line)}th:first-child,td:first-child{text-align:left}
"""


def _page(title, body):
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{escape(title)}</title><style>{CSS}</style></head><body><main>{body}</main></body></html>')


def _natural(line):
    m = re.match(r"(\d+)(.*)", str(line))
    return (0, int(m.group(1)), m.group(2)) if m else (1, 0, str(line))


def render_day(rep: dict) -> str:
    t, q = rep["TOTAL"], rep["QUALITY"]
    per = {}
    for r in rep["LINES"]:
        a = per.setdefault(r["LINE"], dict(s=0, c=0, n=0, u=0))
        a["s"] += r["SCHEDULED"]; a["c"] += r["COMPLETED"]
        a["n"] += r["NOT_SEEN"]; a["u"] += r["UNKNOWN"]
    rows = sorted(per.items(), key=lambda kv: (-kv[1]["s"], _natural(kv[0])))
    mx = max((a["s"] for _, a in rows), default=1)
    bars = []
    for line, a in rows:
        den = a["s"] - a["u"]
        pct = f'{round(100 * a["c"] / den)}%' if den else "n/a"
        tip = (f'Line {line}: {a["c"]} completed, {a["n"]} not seen, '
               f'{a["u"]} unknown of {a["s"]} scheduled')
        bars.append(
            f'<div class="r" title="{escape(tip)}"><span class="l">{escape(str(line))}</span>'
            f'<div><div class="bar" style="width:{100 * a["s"] / mx:.1f}%">'
            f'<span style="width:{100 * a["c"] / a["s"]:.2f}%;background:var(--ok)"></span></div></div>'
            f'<span class="n">{a["c"]} / {a["s"]} · {pct}</span></div>')

    warn = ""
    if rep.get("SIMULATED"):
        warn += '<div class="warn"><b>Simulated example.</b> Real schedule, invented sightings. Not real STCP performance.</div>'
    if not rep["RELIABLE"]:
        warn += ('<div class="warn"><b>Low-confidence day.</b> '
                 f'Poll coverage {q["POLL_COVERAGE_PCT"]}%, longest gap {q["MAX_POLL_GAP_MIN"]} min, '
                 f'{q["UNMATCHED_PCT"]}% of live trips not in the static GTFS. '
                 'Treat the percentages with care.</div>')
    pct_total = "n/a" if t["PCT_COMPLETED"] is None else f'{t["PCT_COMPLETED"]}%'
    unk = f'<div><span>Unknown (no polling)</span><b>{t["UNKNOWN"]:,}</b></div>' if t["UNKNOWN"] else ""
    body = (
        f'<p class="sub"><a href="index.html">&larr; all days</a></p>'
        f'<h1>Weekday trips completed: {escape(rep["SERVICE_DATE"])}</h1>'
        f'<p class="sub">Generated {escape(rep["GENERATED_AT"])} &middot; both directions summed per line</p>{warn}'
        f'<div class="m"><div><span>Scheduled</span><b>{t["SCHEDULED"]:,}</b></div>'
        f'<div><span>Completed</span><b>{t["COMPLETED"]:,} ({pct_total})</b></div>'
        f'<div><span>Not seen</span><b>{t["NOT_SEEN"]:,}</b></div>{unk}</div>'
        '<div class="lg"><span><i style="background:var(--ok)"></i>Completed</span>'
        '<span><i style="background:var(--card);border:.5px solid var(--line)"></i>Not seen (full bar = scheduled)</span></div>'
        + "".join(bars) +
        f'<p class="cap">{len(rows)} lines, sorted by scheduled trips. Completed = the trip was seen running at any point. '
        f'Percentages exclude trips with no polling coverage.</p>')
    return _page(f'Trips completed {rep["SERVICE_DATE"]}', body)


def render_index(reports: list) -> str:
    trs = []
    for r in sorted(reports, key=lambda r: r["SERVICE_DATE"], reverse=True):
        t = r["TOTAL"]
        pct = "n/a" if t["PCT_COMPLETED"] is None else f'{t["PCT_COMPLETED"]}%'
        flag = "" if r["RELIABLE"] else " (low confidence)"
        sim = " [simulated]" if r.get("SIMULATED") else ""
        d = escape(r["SERVICE_DATE"])
        trs.append(f'<tr><td><a href="{d}.html">{d}</a>{sim}</td><td>{t["SCHEDULED"]:,}</td>'
                   f'<td>{t["COMPLETED"]:,}</td><td>{pct}{flag}</td></tr>')
    body = ('<h1>STCP weekday trips completed</h1><p class="sub">One page per weekday service day.</p>'
            '<table><tr><th>Date</th><th>Scheduled</th><th>Completed</th><th>%</th></tr>'
            + "".join(trs) + '</table>')
    return _page("STCP trips completed: archive", body)


def write_archive(rep: dict, root: Path):
    arch, data = root / "archive", root / "data"
    arch.mkdir(exist_ok=True)
    (arch / f'{rep["SERVICE_DATE"]}.html').write_text(render_day(rep), encoding="utf-8")
    reports = [json.loads(p.read_text(encoding="utf-8"))
               for p in sorted(data.glob("????-??-??.json"))]
    (arch / "index.html").write_text(render_index(reports), encoding="utf-8")
