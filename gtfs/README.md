Put the static STCP GTFS here as `gtfs_feed.zip` **or** set the repo variable `GTFS_URL`
(Settings -> Secrets and variables -> Actions -> Variables) so the job downloads a fresh copy each run.
The zip must cover the service date being reported (check `feed_info.txt`).
