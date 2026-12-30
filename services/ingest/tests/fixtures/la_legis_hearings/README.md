# Louisiana committee-meeting fixtures (K-512)

Recorded on 2026-12-05 with

```
python -m kestrel_ingest.adapters.la_legis.hearings_record . 2026-12-05 26189 26182 26186
```

through `PoliteClient` with the fixture recording User-Agent, one request a second.

- `bycmte.html`: `legis.la.gov/legis/ByCmte.aspx`, the 14 House, Senate and joint meetings still
  ahead on December 5, 2026.
- `agenda-26189.html`: House and Governmental Affairs, December 10, 2026.
- `agenda-26182.html`: Education, December 10, 2026, with an `Agenda Revised` note.
- `agenda-26186.html`: Joint Legislative Committee on the Budget, December 10, 2026.

The source keeps no past-meeting list, so there is no older fixture. Tests read these files and
never call the site.
