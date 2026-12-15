#!/usr/bin/env python3
"""Daily report: % of scheduled weekday trips completed, per line and direction.

    python report/report.py                 # report for the last finished service day
    python report/report.py --date 2026-12-15

Env: DATABASE_URL (required), GTFS_URL (optional; else GTFS_PATH, default gtfs/gtfs_feed.zip)
"""
import argparse
import csv
import io
import json
import os
import re
import sys
import zipfile
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

import render_html

LISBON = ZoneInfo("Europe/Lisbon")
WINDOW_PAD = 3600            # a trip may be assigned a vehicle / run late within +-1h of its schedule
MAX_UNMATCHED_PCT = 5.0     # live trips with no scheduled match
MIN_COVERAGE_PCT = 80.0     # share of expected 1-minute polls that succeeded
MAX_GAP_MIN = 15.0          # longest hole between successful polls
ROOT = Path(__file__).resolve().parent.parent
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def trip_key(trip_id: str) -> str:  # same rule as the regexp in supabase/setup.sql
    parts = trip_id.split("|")
    if len(parts) >= 3:
        del parts[1]
    return "|".join(parts)


def natural(line: str):
    m = re.match(r"(\d+)(.*)", str(line))
    return (0, int(m.group(1)), m.group(2)) if m else (1, 0, str(line))


# ---------------------------------------------------------------- static GTFS
def open_gtfs() -> zipfile.ZipFile:
    url = os.environ.get("GTFS_URL")
    if url:
        try:
            import requests
            r = requests.get(url, timeout=120)
            r.raise_for_status()
            print(f"static GTFS downloaded from {url}")
            return zipfile.ZipFile(io.BytesIO(r.content))
        except Exception as e:  # noqa: BLE001
            print(f"WARNING: could not download GTFS ({e}); falling back to local file")
    path = ROOT / os.environ.get("GTFS_PATH", "gtfs/gtfs_feed.zip")
    if not path.exists():
        sys.exit(f"No static GTFS: set GTFS_URL or put the zip at {path}")
    return zipfile.ZipFile(path)


def read_csv(z, name, **kw):
    try:
        return pd.read_csv(z.open(name), dtype=str, **kw)
    except (KeyError, pd.errors.EmptyDataError):
        return pd.DataFrame()


def active_services(cal, cd, d: date) -> set:
    ds = d.strftime("%Y%m%d")
    s = set()

    if len(cal):
        m = (
            (cal.start_date <= ds)
            & (cal.end_date >= ds)
            & (cal[DAYS[d.weekday()]] == "1")
        )
        s |= set(cal.loc[m, "service_id"])

    if len(cd):
        on = cd[cd.date == ds]
        s |= set(on[on.exception_type == "1"].service_id)
        s -= set(on[on.exception_type == "2"].service_id)

    if s or not len(cd):
        return s

    dates = pd.to_datetime(cd["date"], format="%Y%m%d", errors="coerce").dropna()
    latest_date = dates.max().date()

    # Only extend service beyond the feed's final listed date.
    if d <= latest_date:
        return s

    same_weekdays = sorted({
        item.date() for item in dates
        if item.date() < d and item.date().weekday() == d.weekday()
    }, reverse=True)

    for source_date in same_weekdays:
        on = cd[cd.date == source_date.strftime("%Y%m%d")]
        fallback = set(on[on.exception_type == "1"].service_id)
        fallback -= set(on[on.exception_type == "2"].service_id)

        if fallback:
            print(
                f"WARNING: no GTFS service listed for {d}; "
                f"using {source_date}'s weekday schedule as a template."
            )
            return fallback

    return s


def to_secs(series: pd.Series) -> np.ndarray:
    p = series.str.split(":", expand=True).astype(int)
    return (p[0] * 3600 + p[1] * 60 + p[2]).to_numpy()


def scheduled_trips(z, d: date) -> pd.DataFrame:
    """One row per scheduled trip on service date d: key, line, direction, start/end (s after midnight)."""
    svc = active_services(read_csv(z, "calendar.txt"), read_csv(z, "calendar_dates.txt"), d)
    trips, routes = read_csv(z, "trips.txt"), read_csv(z, "routes.txt")
    t = trips[trips.service_id.isin(svc)][["trip_id", "route_id", "direction_id"]]
    t = t.merge(routes[["route_id", "route_short_name"]], on="route_id")
    if t.empty:
        sys.exit(f"Static GTFS has no service for {d}. It is probably expired - update it.")
    ids, parts = set(t.trip_id), []
    for ch in pd.read_csv(z.open("stop_times.txt"), dtype=str, chunksize=500_000,
                          usecols=["trip_id", "arrival_time", "departure_time"]):
        ch = ch[ch.trip_id.isin(ids)]
        if len(ch):
            parts.append(pd.DataFrame({"trip_id": ch.trip_id.values,
                                       "a": to_secs(ch.arrival_time), "d": to_secs(ch.departure_time)}))
    st = pd.concat(parts).groupby("trip_id").agg(start=("d", "min"), end=("a", "max")).reset_index()
    t = t.merge(st, on="trip_id")
    t["key"] = t.trip_id.map(trip_key)
    t = t.drop_duplicates("key")
    return t.rename(columns={"route_short_name": "line", "direction_id": "direction"})


# ------------------------------------------------------------------- the maths
def build_report(d: date, sched: pd.DataFrame, obs: pd.DataFrame, ok_polls: np.ndarray,
                 failed_polls: int = 0, known_keys=None) -> dict:
    """sched: key,line,direction,start,end. obs: trip_key, first_seen, last_seen (epoch s).
    ok_polls: sorted epoch seconds of successful polls."""
    base = datetime.combine(d, time(0), tzinfo=LISBON).timestamp()
    s = sched.copy()
    s["abs_start"], s["abs_end"] = base + s.start, base + s.end

    # Match each scheduled trip to the observations of its key that fall within its time window.
    s = s.reset_index(drop=True)
    cand = s[["key", "abs_start", "abs_end"]].reset_index().merge(obs, left_on="key", right_on="trip_key")
    cand = cand[(cand.last_seen >= cand.abs_start - WINDOW_PAD) & (cand.first_seen <= cand.abs_end + WINDOW_PAD)]
    m = cand.groupby("index").agg(first=("first_seen", "min"), last=("last_seen", "max"))
    s = s.join(m)
    seen = s["first"].notna().to_numpy()

    completed = seen                              # seen running at all = the trip was done

    lo = np.searchsorted(ok_polls, s.abs_start.to_numpy() - 60, side="left")
    hi = np.searchsorted(ok_polls, s.abs_end.to_numpy() + 60, side="right")
    unknown = ~seen & ((hi - lo) == 0)          # nobody was polling while this trip should have run
    s["status"] = np.select([completed, unknown], ["completed", "unknown"], "not_seen")

    # data-quality checks
    span0, span1 = s.abs_start.min(), s.abs_end.max()
    in_span = ok_polls[(ok_polls >= span0) & (ok_polls <= span1)]
    expected = (span1 - span0) / 60
    coverage = float(100 * len(in_span) / expected) if expected else 0.0
    edges = np.concatenate([[span0], in_span, [span1]])
    max_gap = float(np.diff(edges).max() / 60)
    # Live trips seen during this day's span whose key does not exist anywhere in the static GTFS
    # (e.g. the timetable changed and the static file is outdated).
    win = obs[(obs.last_seen >= span0 - WINDOW_PAD) & (obs.first_seen <= span1 + WINDOW_PAD)]
    n_obs_keys = win.trip_key.nunique()
    known = set(known_keys) if known_keys is not None else set(sched.key)
    unmatched = len(set(win.trip_key) - known)
    unmatched_pct = float(100 * unmatched / n_obs_keys) if n_obs_keys else 100.0
    reliable = coverage >= MIN_COVERAGE_PCT and max_gap <= MAX_GAP_MIN and unmatched_pct <= MAX_UNMATCHED_PCT

    def counts(g):
        n = len(g)
        c = (g.status == "completed").sum()
        ns = (g.status == "not_seen").sum(); u = (g.status == "unknown").sum()
        den = n - u
        return {"SCHEDULED": int(n), "COMPLETED": int(c),
                "NOT_SEEN": int(ns), "UNKNOWN": int(u),
                "PCT_COMPLETED": round(float(100 * c / den), 1) if den else None}

    lines = []
    for (line, direction), g in s.groupby(["line", "direction"]):
        lines.append({"LINE": line, "DIRECTION": int(direction), **counts(g)})
    lines.sort(key=lambda r: (natural(r["LINE"]), r["DIRECTION"]))
    return {
        "SERVICE_DATE": d.isoformat(),
        "GENERATED_AT": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "RELIABLE": bool(reliable),
        "QUALITY": {"POLL_COVERAGE_PCT": round(coverage, 1), "MAX_POLL_GAP_MIN": round(max_gap, 1),
                    "FAILED_POLLS": int(failed_polls), "LIVE_TRIPS_IN_WINDOW": int(n_obs_keys),
                    "UNMATCHED_LIVE_TRIPS": int(unmatched), "UNMATCHED_PCT": round(unmatched_pct, 1)},
        "TOTAL": counts(s),
        "LINES": lines,
    }


# -------------------------------------------------------------------- DB + IO
def fetch_from_db(d: date):
    import psycopg
    base = datetime.combine(d, time(0), tzinfo=LISBON)
    w0, w1 = base, base + timedelta(hours=30)      # a service day runs 00:30 -> ~25:40
    with psycopg.connect(os.environ["DATABASE_URL"], prepare_threshold=None) as conn:
        rows = conn.execute("SELECT trip_key, first_seen, last_seen FROM trips_seen WHERE last_seen >= %s AND first_seen < %s",
                            (w0 - timedelta(hours=2), w1 + timedelta(hours=2))).fetchall()
        polls = conn.execute("SELECT ts, ok FROM polls WHERE ts >= %s AND ts < %s ORDER BY ts",
                             (w0, w1)).fetchall()
    obs = pd.DataFrame([(k.decode() if isinstance(k, bytes) else k, f.timestamp(), l.timestamp())
                        for k, f, l in rows],
                       columns=["trip_key", "first_seen", "last_seen"])
    ok = np.array(sorted(t.timestamp() for t, good in polls if good))
    return obs, ok, sum(1 for _, good in polls if not good)


def prune(days: int):
    import psycopg
    with psycopg.connect(os.environ["DATABASE_URL"], prepare_threshold=None) as conn:
        conn.execute("DELETE FROM trips_seen WHERE last_seen < now() - make_interval(days => %s)", (days,))
        conn.execute("DELETE FROM polls WHERE ts < now() - make_interval(days => %s)", (days,))


def write_outputs(rep: dict):
    out = ROOT / "data"
    out.mkdir(exist_ok=True)
    text = json.dumps(rep, ensure_ascii=False, indent=1)
    (out / f"{rep['SERVICE_DATE']}.json").write_text(text, encoding="utf-8")
    (out / "latest.json").write_text(text, encoding="utf-8")
    render_html.write_archive(rep, ROOT)
    hist = out / "history.csv"
    cols = ["date", "line", "direction", "scheduled", "completed", "not_seen",
            "unknown", "pct_completed", "reliable"]
    rows = []
    if hist.exists():
        rows = [r for r in csv.DictReader(hist.open(encoding="utf-8")) if r["date"] != rep["SERVICE_DATE"]]
    for r in rep["LINES"]:
        rows.append({"date": rep["SERVICE_DATE"], "line": r["LINE"], "direction": r["DIRECTION"],
                     "scheduled": r["SCHEDULED"], "completed": r["COMPLETED"],
                     "not_seen": r["NOT_SEEN"], "unknown": r["UNKNOWN"],
                     "pct_completed": "" if r["PCT_COMPLETED"] is None else r["PCT_COMPLETED"],
                     "reliable": rep["RELIABLE"]})
    rows.sort(key=lambda r: (r["date"], natural(r["line"]), int(r["direction"])))
    with hist.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", help="service date YYYY-MM-DD (default: yesterday)")
    ap.add_argument("--retention-days", type=int, default=21)
    ap.add_argument("--no-prune", action="store_true")
    a = ap.parse_args()
    now = datetime.now(LISBON)
    d = date.fromisoformat(a.date) if a.date else now.date() - timedelta(days=1)
    if d.weekday() >= 5:
        print(f"{d} is a weekend - skipped (weekdays only).")
        return
    z = open_gtfs()
    sched = scheduled_trips(z, d)
    known = set(read_csv(z, "trips.txt").trip_id.map(trip_key))
    obs, ok_polls, failed = fetch_from_db(d)
    if len(ok_polls) == 0:
        sys.exit(f"No successful polls recorded for {d}; nothing to report.")
    rep = build_report(d, sched, obs, ok_polls, failed, known)
    write_outputs(rep)
    t = rep["TOTAL"]
    print(f"{d}: {t['COMPLETED']}/{t['SCHEDULED']} completed ({t['PCT_COMPLETED']}%), "
          f"unknown={t['UNKNOWN']}, reliable={rep['RELIABLE']}, quality={rep['QUALITY']}")
    if not a.no_prune:
        prune(a.retention_days)


if __name__ == "__main__":
    main()
