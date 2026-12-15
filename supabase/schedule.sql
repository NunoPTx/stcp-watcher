-- Run AFTER the Edge Function is deployed and tested.
-- Replace YOUR_PROJECT_REF (Project Settings -> General) and YOUR_COLLECT_KEY (the same value as the secret).
create extension if not exists pg_cron;
create extension if not exists pg_net;

select cron.schedule('stcp-collect', '* * * * *', $$
  select net.http_post(
    url := 'https://YOUR_PROJECT_REF.supabase.co/functions/v1/collect',
    headers := '{"Content-Type": "application/json", "x-collect-key": "YOUR_COLLECT_KEY"}'::jsonb,
    body := '{}'::jsonb,
    timeout_milliseconds := 60000
  );
$$);

-- Housekeeping, daily 04:15 UTC: raw rows are only needed until the daily report has run.
select cron.schedule('stcp-cleanup', '15 4 * * *', $$
  delete from public.trips_seen where last_seen < now() - interval '21 days';
  delete from public.polls      where ts        < now() - interval '21 days';
  delete from cron.job_run_details where end_time < now() - interval '3 days';
$$);

-- To stop collecting:  select cron.unschedule('stcp-collect');
