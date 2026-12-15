-- Run once in Supabase: SQL Editor -> New query -> paste -> Run.

-- One row per *run* of a trip. A trip_id repeats every day (and trips can cross midnight),
-- so sightings of the same trip_id more than 30 minutes apart start a new row.
-- Only trip_id is indexed and fillfactor leaves room, so the once-a-minute update of last_seen
-- stays a cheap in-page (HOT) update and the table does not bloat on a small free database.
create table if not exists public.trips_seen (
    id         bigserial   primary key,
    trip_id    text        not null,   -- as in the live feed (with version number)
    trip_key   text        not null,   -- without version number; joins to the static GTFS
    route      text,
    direction  int,
    first_seen timestamptz not null,
    last_seen  timestamptz not null,
    n_obs      int         not null default 1
) with (fillfactor = 70);
create index if not exists trips_seen_trip_idx on public.trips_seen (trip_id);

create table if not exists public.polls (
    id         bigserial   primary key,
    ts         timestamptz not null,
    ok         boolean     not null,
    n_vehicles int,
    n_stale    int,
    error      text
);
create index if not exists polls_ts_idx on public.polls (ts);

-- Nobody should reach this data through the public API: RLS on, no policies.
-- (The Edge Function and the GitHub report connect straight to Postgres, which bypasses RLS.)
alter table public.trips_seen enable row level security;
alter table public.polls      enable row level security;

create or replace function public.collect_poll(
    feed       jsonb,
    err        text        default null,
    fetched_at timestamptz default now()
) returns jsonb
language plpgsql
as $$
declare
    v_total int := 0; v_valid int := 0; v_stale int := 0; v_trips int := 0;
begin
    if err is not null then
        insert into public.polls (ts, ok, error) values (fetched_at, false, left(err, 300));
        return jsonb_build_object('ok', false, 'error', left(err, 300));
    end if;
    if feed is null or jsonb_typeof(feed) <> 'array' then
        insert into public.polls (ts, ok, error) values (fetched_at, false, 'feed is not a JSON array');
        return jsonb_build_object('ok', false, 'error', 'feed is not a JSON array');
    end if;

    drop table if exists pg_temp._parsed;
    drop table if exists pg_temp._in;

    create temp table _parsed on commit drop as
    select e->>'tripId'                                                       as trip_id,
           nullif(e->>'routeShortName', '')                                    as route,
           case when jsonb_typeof(e->'directionId') = 'number' then (e->>'directionId')::int end as direction,
           case when jsonb_typeof(e->'timestamp')   = 'number' then to_timestamp((e->>'timestamp')::double precision) end as ts
    from jsonb_array_elements(feed) as t(e)
    where jsonb_typeof(e) = 'object';

    v_total := jsonb_array_length(feed);
    select count(*) filter (where trip_id is not null and ts is not null),
           count(*) filter (where trip_id is not null and ts is not null
                            and ts < fetched_at - interval '10 minutes')
      into v_valid, v_stale
      from _parsed;

    -- vehicles whose last GPS timestamp is older than 10 min are ignored (stale)
    create temp table _in on commit drop as
    select trip_id, min(route) as route, min(direction) as direction, min(ts) as f, max(ts) as l
    from _parsed
    where trip_id is not null and ts is not null and ts >= fetched_at - interval '10 minutes'
    group by trip_id;

    select count(*) into v_trips from _in;

    with upd as (
        update public.trips_seen s
           set first_seen = least(s.first_seen, i.f),
               last_seen  = greatest(s.last_seen, i.l),
               n_obs      = s.n_obs + 1
          from _in i
         where s.trip_id = i.trip_id
           and s.last_seen  >= i.f - interval '30 minutes'
           and s.first_seen <= i.l + interval '30 minutes'
        returning s.trip_id
    )
    insert into public.trips_seen (trip_id, trip_key, route, direction, first_seen, last_seen)
    select i.trip_id,
           regexp_replace(i.trip_id, '^([^|]*)\|[^|]*\|(.*)$', '\1|\2'),   -- drop the version part
           i.route, i.direction, i.f, i.l
      from _in i
     where not exists (select 1 from upd u where u.trip_id = i.trip_id);

    insert into public.polls (ts, ok, n_vehicles, n_stale) values (fetched_at, true, v_total, v_stale);

    return jsonb_build_object('ok', true, 'vehicles', v_total, 'invalid', v_total - v_valid,
                              'stale', v_stale, 'trips', v_trips);
end;
$$;

-- Only the database owner (the Edge Function's direct connection) may call it, not the public API.
revoke execute on function public.collect_poll(jsonb, text, timestamptz) from public, anon, authenticated;
