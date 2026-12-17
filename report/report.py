import csv, io, json, os, re, sys, zipfile
from datetime import date, datetime, timedelta, timezone
from html import escape
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Lisbon")
ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "report" / "site"
EARLY = timedelta(minutes=60)
LATE = timedelta(minutes=120)
MAX_GAP = timedelta(minutes=3)


def key(trip_id):
    return re.sub(r"^([^|]*)\|[^|]*\|(.*)$", r"\1|\2", trip_id)


def rows(z, name):
    if name not in z.namelist():
        return
    with z.open(name) as f:
        yield from csv.DictReader(io.TextIOWrapper(f, "utf-8-sig"))


def services(z, day):
    stamp = day.strftime("%Y%m%d")
    weekday = day.strftime("%A").lower()
    active = {r["service_id"] for r in rows(z, "calendar.txt")
              if r[weekday] == "1" and r["start_date"] <= stamp <= r["end_date"]}
    for r in rows(z, "calendar_dates.txt"):
        if r["date"] == stamp:
            if r["exception_type"] == "1":
                active.add(r["service_id"])
            else:
                active.discard(r["service_id"])
    return active


def pick_feed(day):
    feeds = sorted((ROOT / "gtfs").glob("*.zip"), key=lambda p: feed_start(p), reverse=True)
    for path in feeds:
        with zipfile.ZipFile(path) as z:
            if services(z, day):
                return path
    sys.exit(f"No GTFS zip in gtfs/ has service on {day}")


def feed_start(path):
    with zipfile.ZipFile(path) as z:
        for r in rows(z, "feed_info.txt"):
            return r.get("feed_start_date", ""), path.name
    return "", path.name


def at(day, seconds):
    noon = datetime(day.year, day.month, day.day, 12, tzinfo=TZ).astimezone(timezone.utc)
    return noon - timedelta(hours=12) + timedelta(seconds=seconds)


def secs(text):
    h, m, s = map(int, text.split(":"))
    return h * 3600 + m * 60 + s


def load(z, days):
    active = {d: services(z, d) for d in days}
    trips, known = {}, set()
    for r in rows(z, "trips.txt"):
        known.add(key(r["trip_id"]))
        if any(r["service_id"] in s for s in active.values()):
            trips[r["trip_id"]] = r
    times = {}
    for r in rows(z, "stop_times.txt"):
        tid = r["trip_id"]
        if tid in trips:
            for value in (r["departure_time"], r["arrival_time"]):
                if value:
                    n = secs(value)
                    lo, hi = times.get(tid, (n, n))
                    times[tid] = (min(lo, n), max(hi, n))
    schedule = {d: [(key(t), r, times[t]) for t, r in trips.items()
                    if r["service_id"] in active[d] and t in times] for d in days}
    routes = {r["route_id"]: r for r in rows(z, "routes.txt")}
    return schedule, known, routes


def fetch(start, end):
    import psycopg
    with psycopg.connect(os.environ["SUPABASE_URL"], prepare_threshold=None) as db:
        seen = db.execute(
            "select trip_id, route, first_seen, last_seen from public.trips_seen "
            "where last_seen >= %s and first_seen <= %s", (start, end)).fetchall()
        polls = [r[0] for r in db.execute(
            "select ts from public.polls where ok and ts between %s and %s order by ts", (start, end))]
    return seen, polls


def find_gaps(polls, start, end):
    points = [start] + [p for p in polls if start <= p <= end] + [end]
    return [(a, b) for a, b in zip(points, points[1:]) if b - a > MAX_GAP]


def hm(moment):
    return moment.astimezone(TZ).strftime("%H:%M")


def clock(seconds):
    return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}"


def pct(done, total):
    return f"{100 * done / total:.1f}%" if total else "-"


def table(head, body):
    cells = "".join(f"<th>{h}</th>" for h in head)
    lines = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in body)
    return f'<div class="wrap"><table><tr>{cells}</tr>{lines}</table></div>'


def page(title, body):
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title><style>
body{{font-family:system-ui,-apple-system,'Segoe UI',Roboto,sans-serif;background:#111318;color:#f0f1f5;max-width:900px;margin:0 auto;padding:16px}}
h1{{font-size:20px}}h2{{font-size:15px;margin-top:28px}}a{{color:#187ec2}}p,summary{{color:#9098a8;font-size:13px}}
.cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:8px}}
.card{{background:#1a1d24;border:1px solid #25282f;border-radius:7px;padding:12px}}.card b{{display:block;font-size:22px}}.card span{{color:#9098a8;font-size:12px}}
.warn{{border:1px solid #ff7900;border-radius:7px;padding:10px 12px;color:#ff7900;font-size:13px;margin:12px 0}}
.wrap{{overflow-x:auto}}table{{width:100%;border-collapse:collapse;background:#1a1d24;font-size:13px}}
th,td{{text-align:left;padding:7px 10px;border-bottom:1px solid #25282f}}th{{color:#9098a8;font-size:11px;text-transform:uppercase}}
.badge{{display:inline-block;min-width:46px;text-align:center;border-radius:6px;padding:4px 6px;font-weight:700}}
details{{margin:6px 0}}
</style></head><body>{body}</body></html>"""


def build(day, routes, schedule, known, seen, polls, now, feed_name):
    previous, today = schedule[day - timedelta(1)], schedule[day]
    sightings = {}
    for i, (trip_id, _, first, last) in enumerate(seen):
        sightings.setdefault(key(trip_id), []).append((i, first, last))

    matched = set()

    def match(service_day, k, span):
        lo, hi = at(service_day, span[0]) - EARLY, at(service_day, span[1]) + LATE
        hits = [i for i, first, last in sightings.get(k, []) if first <= hi and last >= lo]
        matched.update(hits)
        return bool(hits)

    for k, _, span in previous:
        match(day - timedelta(1), k, span)
    lines = {}
    for k, trip, span in sorted(today, key=lambda t: t[2]):
        line = lines.setdefault(trip["route_id"], {"done": 0, "missed": []})
        if match(day, k, span):
            line["done"] += 1
        else:
            line["missed"].append((span[0], trip.get("trip_headsign", ""), k))

    total = len(today)
    done = sum(l["done"] for l in lines.values())
    start = at(day, min(t[2][0] for t in today))
    end = min(at(day, max(t[2][1] for t in today)), now)
    gaps = find_gaps(polls, start, end)
    gap_minutes = round(sum((b - a).total_seconds() for a, b in gaps) / 60)

    def badge(route_id):
        r = routes.get(route_id, {})
        bg, fg = r.get("route_color") or "4a4f5a", r.get("route_text_color") or "ffffff"
        name = r.get("route_short_name") or route_id
        return f'<span class="badge" style="background:#{escape(bg)};color:#{escape(fg)}">{escape(name)}</span>'

    order = sorted(lines, key=lambda r: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", r)])
    cards = "".join(f'<div class="card"><b>{v}</b><span>{n}</span></div>' for n, v in (
        ("Trips scheduled", total), ("Trips done", done), ("Trips missed", total - done),
        ("Service done", pct(done, total))))

    body = f'<p><a href="index.html">All days</a></p><h1>STCP service report, {day:%A %d %B %Y}</h1><div class="cards">{cards}</div>'
    if gaps:
        listed = ", ".join(f"{hm(a)} to {hm(b)} ({round((b - a).total_seconds() / 60)} min)" for a, b in gaps)
        body += f'<div class="warn">Collection gaps: {gap_minutes} min in total. Missed trips may be overstated. {listed}</div>'
    if total and done / total < 0.2:
        body += '<div class="warn">Very few trips matched. Check that the GTFS in gtfs/ is the current one.</div>'

    body += "<h2>By line</h2>" + table(("Line", "n Done", "n Missed", "%"), [
        (badge(r), lines[r]["done"], len(lines[r]["missed"]),
         pct(lines[r]["done"], lines[r]["done"] + len(lines[r]["missed"]))) for r in order])

    body += "<h2>Missed trips</h2>"
    for r in order:
        missed = lines[r]["missed"]
        if missed:
            body += f"<details><summary>{badge(r)} {len(missed)} missed</summary>" + table(
                ("Departure", "Headsign", "Trip"),
                [(clock(s), escape(h), escape(k)) for s, h, k in missed]) + "</details>"

    window = (at(day, 4 * 3600), at(day + timedelta(1), 4 * 3600))
    scheduled_keys = {t[0] for t in today}
    extra = []
    for i, (trip_id, route, first, last) in enumerate(seen):
        if i in matched or not window[0] <= first < window[1]:
            continue
        k = key(trip_id)
        if k not in known:
            reason = "Not in GTFS"
        elif k not in scheduled_keys:
            reason = "Not scheduled this day"
        else:
            reason = "Outside scheduled time"
        extra.append((escape(route or ""), escape(trip_id), hm(first), hm(last), reason))
    body += f"<h2>Flagged trips ({len(extra)})</h2>"
    body += table(("Line", "Trip", "First seen", "Last seen", "Reason"), sorted(extra)) if extra else "<p>None.</p>"
    body += f"<p>GTFS: {escape(feed_name)}. Times are Lisbon time. Generated {now.astimezone(TZ):%Y-%m-%d %H:%M}.</p>"

    summary = {"total": total, "done": done, "gap": gap_minutes}
    return page(f"STCP report {day}", body), summary


def write_index():
    history = SITE / "summary.json"
    data = json.loads(history.read_text()) if history.exists() else {}
    body = "<h1>STCP service reports</h1>" + table(
        ("Day", "Done", "Missed", "Scheduled", "%", "Gaps"),
        [(f'<a href="{d}.html">{d}</a>', s["done"], s["total"] - s["done"], s["total"],
          pct(s["done"], s["total"]), f'{s["gap"]} min' if s["gap"] else "-")
         for d, s in sorted(data.items(), reverse=True)])
    (SITE / "index.html").write_text(page("STCP service reports", body), encoding="utf-8")


def main():
    now = datetime.now(timezone.utc)
    arg = sys.argv[1] if len(sys.argv) > 1 else ""
    day = date.fromisoformat(arg) if arg else now.astimezone(TZ).date() - timedelta(1)
    path = pick_feed(day)
    with zipfile.ZipFile(path) as z:
        schedule, known, routes = load(z, [day - timedelta(1), day])
    if not schedule[day]:
        sys.exit(f"No trips scheduled on {day}")
    seen, polls = fetch(at(day, 0) - timedelta(hours=3), at(day + timedelta(1), 12 * 3600))
    if not polls:
        sys.exit(f"No successful polls for {day}, nothing to report")
    html, summary = build(day, routes, schedule, known, seen, polls, now, path.name)
    SITE.mkdir(parents=True, exist_ok=True)
    (SITE / f"{day}.html").write_text(html, encoding="utf-8")
    history = SITE / "summary.json"
    data = json.loads(history.read_text()) if history.exists() else {}
    data[str(day)] = summary
    history.write_text(json.dumps(data, indent=1, sort_keys=True))
    write_index()
    print(day, summary)


if __name__ == "__main__":
    main()
