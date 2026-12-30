# Kentucky committee-meeting fixtures (K-512)

Recorded on 2026-12-05 with

```
python -m kestrel_ingest.adapters.ky_lrc.hearings_record . --calendar \
    --list house-standing-committee \
    --detail "https://legislature.ky.gov/Committees/Pages/Committee-Details.aspx?CommitteeRSN=84&CommitteeType=House%20Standing%20Committee 84" \
    --materials "https://apps.legislature.ky.gov/CommitteeDocuments/81 81" \
    --agendas "https://apps.legislature.ky.gov/CommitteeDocuments/81/44280/House%20A%26R%20Agenda%204-15-2026.pdf a-r-2026-04-15"
```

through `PoliteClient` with the fixture recording User-Agent, one request a second.

- `calendar.html`: the Legislative Calendar for the week of December 7, 2026, with four
  statutory/joint committee meetings and their agenda text.
- `list-house-standing-committee.html`: the 29 House standing-committee detail links.
- `detail-84.html`: the House Appropriations & Revenue committee page, with its materials link.
- `materials-81.html`: that committee's Meeting Materials, dates back through prior years.
- `agenda-a-r-2026-04-15.pdf`: the April 15, 2026 agenda, naming SB 197 and the room.

Tests read these files and never call the sites.
