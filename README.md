# STCP trip completion tracker

Measures, per **line** and **direction**, what % of the scheduled **weekday** trips were seen running in the
live vehicle feed. Weekends are ignored by the report for now.

```
Supabase pg_cron (every minute)
   -> Edge Function "collect" -> fetches the live feed (your proxy) -> Postgres (Supabase)
                                                                          |
GitHub Actions (daily) <------------------------ reads -------------------+
   + static GTFS  ->  data/YYYY-MM-DD.json, latest.json, history.csv
                      archive/YYYY-MM-DD.html + archive/index.html      (committed to the repo)
```

Accounts needed: **GitHub** and **Supabase** (both free), plus your existing feed proxy.

## Setup

1. **GitHub** - create a repo and push this folder. (Public repos get unlimited free Actions minutes.)
2. **Supabase** - New project (pick a nearby region, save the database password).
3. **Database** - SQL Editor -> New query -> paste `supabase/setup.sql` -> Run.
4. **Edge Function** - Edge Functions -> Deploy a new function -> *Via Editor*, name it exactly `collect`,
   paste `supabase/functions/collect/index.ts`, Deploy. Then open the function's settings and switch
   **Enforce JWT verification OFF** (access is protected by a key header instead).
   CLI alternative: `supabase functions deploy collect --no-verify-jwt`.
5. **Secrets** - Edge Functions -> Secrets: add `COLLECT_KEY` = a long random string (e.g. 32+ characters).
   Optional: `FEED_URL` (defaults to `https://stcp-proxy.onrender.com/`).
6. **Test the function** (PowerShell/bash; get `<ref>` from Project Settings -> General):
   `curl -H "x-collect-key: <COLLECT_KEY>" https://<ref>.supabase.co/functions/v1/collect`
   You should get `{"ok":true,"vehicles":...,"trips":...}`; the `trips_seen` and `polls` tables now have rows.
   A 401 means the key is wrong; `{"ok":false,"error":...}` tells you what failed (e.g. the proxy is down).
7. **Schedule it** - open `supabase/schedule.sql`, replace `YOUR_PROJECT_REF` and `YOUR_COLLECT_KEY`,
   run it in the SQL Editor. Check after 2-3 minutes:
   `select count(*) from polls;` should keep growing, and
   `select status, return_message from cron.job_run_details order by start_time desc limit 5;` should say `succeeded`.
8. **GitHub secrets** - repo Settings -> Secrets and variables -> Actions:
   - secret `DATABASE_URL` = Supabase **Session pooler** connection string (Connect button; replace the password
     placeholder). Use the pooler one: GitHub runners are IPv4-only and the direct connection is IPv6-only.
   - the static GTFS: either variable `GTFS_URL` (downloaded each run, preferred) or commit it as `gtfs/gtfs_feed.zip`.
     It must cover the date being reported.
9. **First report** - the workflow runs Tue-Sat 05:30 UTC for the previous day. To try it earlier:
   Actions -> daily-report -> Run workflow, with a date that has collected data (YYYY-MM-DD, a weekday).
10. *(Optional)* Settings -> Pages -> deploy from the branch root, then browse `/archive/`.

## How "completed" is decided

- Live trip IDs carry a timetable version (`300_0_3|351|D1|T1|N7`) that differs from the static GTFS
  (`...|319|...`), so trips are joined on the ID **without** the version.
- A trip ID repeats every day, so one row is stored per *run* (sightings more than 30 min apart start a new row).
- A GTFS service day runs 00:30 -> ~25:40, so two service days overlap after midnight. Each scheduled trip is
  therefore matched to sightings of its ID inside its own time window (+-1 h), not by calendar date.
- **completed** = the trip was seen running at any point (a trip that started counts as done, even if the vehicle
  dropped out later). **not_seen** = never seen. **unknown** = no successful poll happened while it should have
  run; unknown trips are excluded from the percentage.

## Reading the output

`data/latest.json` has `TOTAL`, `LINES` (per line/direction: `SCHEDULED, COMPLETED, NOT_SEEN, UNKNOWN,
PCT_COMPLETED`) and `QUALITY`. **Check `RELIABLE` first**: it is false when poll coverage is under 80%, there was a
gap over 15 min, or over 5% of live trips are missing from the static GTFS (usually an outdated static feed).
If the static GTFS has no service for the date, the job fails on purpose instead of publishing nonsense.
Each run also writes `archive/YYYY-MM-DD.html` (per-line bar chart) and rebuilds `archive/index.html`.
`examples/` has a simulated sample.

## Free-tier limits (checked Dec 2026; they change, re-check)

| Service | Free limit | This project |
|---|---|---|
| Supabase database | 500 MB; free projects pause after 1 week of inactivity | ~50 MB (21-day retention); a write every minute |
| Supabase Edge Functions | 500,000 calls/month; 2 s CPU, 150 s wall clock per call | ~45,000 calls/month |
| GitHub Actions | Unlimited on public repos; 2,000 min/month on private | ~2-3 min per day |
| Your proxy on Render | 750 instance-hours/month per workspace | Polled every minute, so awake ~730 h: keep it the only free service in that workspace |

## Tests

```
python tests/test_collect_sql.py     # needs DATABASE_URL pointing at a throwaway Postgres (roles anon, authenticated)
```
