# Wisconsin committee-schedule fixtures (K-512)

Recorded on 2026-12-05 with

```
python -m kestrel_ingest.adapters.wi_legis.hearings_record . \
    2026-01-05 2026-12-07 2026-12-21
```

through `PoliteClient` with the fixture recording User-Agent, one request a second. The host's
`robots.txt` is empty, so every path is allowed.

- `week-2026-01-05`: the 2026 session's week beginning Monday, January 5. 47 meetings, among
  them a `REVISED:` one and a `CANCELED:` one, with the proposals each committee heard.
- `week-2026-12-07`: one interim Legislative Council meeting, no chamber.
- `week-2026-12-21`: a week with no meetings.

Each is the schedule's print view (`ViewType=listWeek&Print=true`), the same page the live bill
runner reads for today's meetings. Tests read these files and never call the site.
