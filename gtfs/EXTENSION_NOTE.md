# GTFS service-date extension

The source feed's dated service entries ended on 2026-11-26. To let weekday reports run while the publisher's date list is short, calendar_dates.txt has been extended through 2027-12-31.

For each added Monday-Friday date, the active service IDs from the latest listed date with the same weekday were copied as xception_type=1. The source weekday dates used were:

- Friday: 2026-11-20
- Monday: 2026-11-23
- Thursday: 2026-11-26
- Tuesday: 2026-11-24
- Wednesday: 2026-11-25

This is a materialized weekday-repeat assumption, not a new STCP-published timetable. Weekends were not extended because the report is weekday-only. Replace this ZIP and note when a newer GTFS provides dated service. The original ZIP backup is in the Codex work folder for this session.
