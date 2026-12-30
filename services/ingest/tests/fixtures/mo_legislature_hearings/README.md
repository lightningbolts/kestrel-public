# Missouri committee-hearing fixtures (K-512)

Recorded on 2026-12-05 with

```
python -m kestrel_ingest.adapters.mo_legislature.hearings_record . 2026-12-05
```

through `PoliteClient` with the fixture recording User-Agent, honoring
`documents.house.mo.gov`'s 20 second `Crawl-delay`.

- `house.xml`: `271-UpcomingHearingList.XML`, the 2027 session's two joint hearings of
  December 9 and 10, 2026.
- `senate.html`: `www.senate.mo.gov/HearingsSchedule/hrings.htm`, the same two joint hearings,
  each marked `Amended`.

Neither chamber keeps a past hearing schedule, so there is no older fixture: the backfill reads
these same "still ahead" pages. Tests read these files and never call the sites.
