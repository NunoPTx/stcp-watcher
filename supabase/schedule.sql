create extension if not exists pg_cron;
create extension if not exists pg_net;

select cron.schedule('stcp-collect', '* * * * *', $$
  select net.http_post(
    url := 'https://#ID#.supabase.co/functions/v1/quick-action',
    headers := '{"Content-Type": "application/json", "x-collect-key": "#KEY#"}'::jsonb,
    body := '{}'::jsonb,
    timeout_milliseconds := 60000
  );
$$);

select cron.schedule('stcp-cleanup', '15 4 * * *', $$
  delete from public.trips_seen where last_seen < now() - interval '21 days';
  delete from public.polls      where ts        < now() - interval '21 days';
  delete from cron.job_run_details where end_time < now() - interval '3 days';
$$);
