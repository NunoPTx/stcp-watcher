"""Tests for public.collect_poll() against a real Postgres.
    DATABASE_URL=postgresql://user@localhost/db python tests/test_collect_sql.py
Skipped when DATABASE_URL is not set. Needs the roles anon/authenticated (they exist on Supabase)."""
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
URL = os.environ.get("DATABASE_URL")
if not URL:
    print("DATABASE_URL not set - skipping")
    sys.exit(0)
import psycopg  # noqa: E402

FIX = json.loads((ROOT / "tests/fixtures/sample_feed.json").read_text())
T0 = datetime(2026, 11, 3, 12, 0, tzinfo=timezone.utc)


def feed(now, stale=True):
    """Fixture with timestamps rewritten relative to `now` (the stale vehicle stays 1 h old)."""
    out = []
    for v in FIX:
        v = dict(v)
        v["timestamp"] = int((now - timedelta(seconds=5 if v["id"] != "9999" else 3600)).timestamp())
        out.append(v)
    return out


def poll(conn, f, err=None, at=T0):
    return conn.execute("select public.collect_poll(%s::jsonb, %s::text, %s)",
                        (None if f is None else json.dumps(f), err, at)).fetchone()[0]


with psycopg.connect(URL, autocommit=True, prepare_threshold=None) as conn:
    conn.execute((ROOT / "supabase/setup.sql").read_text())
    conn.execute("truncate public.trips_seen, public.polls")

    r = poll(conn, feed(T0))
    assert r == {"ok": True, "vehicles": 5, "invalid": 1, "stale": 1, "trips": 3}, r
    rows = conn.execute("select trip_id, trip_key, n_obs from public.trips_seen order by 1").fetchall()
    assert rows == [("205_0_2|351|D1|T2|N7", "205_0_2|D1|T2|N7", 1),
                    ("300_0_3|351|D1|T1|N7", "300_0_3|D1|T1|N7", 1),
                    ("604_0_1|351|D1|T1|N7", "604_0_1|D1|T1|N7", 1)], rows

    poll(conn, feed(T0 + timedelta(minutes=1)), at=T0 + timedelta(minutes=1))     # same run -> updated
    assert conn.execute("select count(*), max(n_obs) from public.trips_seen").fetchone() == (3, 2)

    poll(conn, feed(T0 + timedelta(hours=2)), at=T0 + timedelta(hours=2))          # >30 min later -> new run
    assert conn.execute("select count(*) from public.trips_seen").fetchone()[0] == 6

    r = poll(conn, None, err="ConnectionError: boom")                              # failed poll is logged
    assert r["ok"] is False
    r = poll(conn, {"not": "a list"})
    assert r["ok"] is False and "array" in r["error"]
    r = poll(conn, [1, "x", None, {"tripId": "a|1|b", "timestamp": "nope"}])      # garbage in, no crash
    assert r["ok"] is True and r["trips"] == 0 and r["invalid"] == 4, r

    polls = conn.execute("select ok, count(*) from public.polls group by 1 order by 1").fetchall()
    assert polls == [(False, 2), (True, 4)], polls
    # the public API roles must not be able to call it
    assert not conn.execute("select has_function_privilege('anon','public.collect_poll(jsonb,text,timestamptz)','execute')").fetchone()[0]
print("ok: collect_poll")
