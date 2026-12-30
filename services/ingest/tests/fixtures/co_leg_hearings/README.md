# Colorado committee-meeting fixtures (K-512)

Recorded on 2026-12-05 with

```
python -m kestrel_ingest.adapters.co_leg.hearings_record . --schedule --committees \
    --committee "https://leg.colorado.gov/committees/2026A/house/Judiciary house-judiciary" \
    --summary 7785 \
    --agenda "https://leg.colorado.gov/agenda/committee/2026111615160812 jbc-2026-12-07"
```

through `PoliteClient` with the fixture recording User-Agent, one request a second.

- `schedule.html`: the Schedule page on December 5, 2026, 19 upcoming meetings.
- `committees.html`: the committee list (56 committee pages).
- `committee-house-judiciary.html`: the House Judiciary page and its activity menu, May 2026
  back through 2025.
- `summary-7785.html`: the May 5, 2026 staff summary, naming HB26-1426, SB26-169, SB26-174,
  SB26-177 and HB26-1427.
- `agenda-jbc-2026-12-07.html`: the Joint Budget Committee agenda for December 7, 2026.

Tests read these files and never call the site.
