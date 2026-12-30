# Oklahoma House floor vote fixtures (K-152, decision 0178)

Recorded once on 2026-11-27 on the archbox with

    python -m kestrel_ingest.adapters.ok_okhouse.record <dir> 1 2 3 40 150 300 450 600 750 900 \
        1000 1050 1100 1200 1300 1400 1500 1600 1700 1800 1900 1940 1950

from `https://former.okhouse.gov`, through `PoliteClient` at 1 request per second, with the
User-Agent `Kestrel/<version> (+https://kestrel.joinclick.co/bot; bot@kestrel.joinclick.co)`
(decision 0027). A first pass the same morning sent `contact omitted` in place of the address; it
was run again with the address, and every file came back byte for byte the same. The host has
no robots.txt (404). The same run checked that a conditional GET of a roll call file with its own
ETag answers 304 with no body. Tests read these files and never call the site (AGENTS.md rule 14).

| File | What it is |
| --- | --- |
| `showvotes-20261127.html.gz` | The vote list's first page: "House Floor Votes for 2026 - 60th Legislature", the 20 newest of 948 items (roll calls 1952 to 1971, May 7 and 14, 2026) |
| `60LEG/OKH01952.TXT.gz` to `OKH01971.TXT.gz` | The 20 roll calls the page lists |
| `60LEG/OKH00001.TXT.gz` | TABLE AMENDMENT, on no bill (measure printed `*`), January 7, 2025 |
| `60LEG/OKH00002.TXT.gz`, `OKH00003.TXT.gz` | ADOPT RESOLUTION on HR 1002 and SCR 1 |
| `60LEG/OKH00450.TXT.gz`, `OKH01200.TXT.gz` | SUSPEND HOUSE RULES, on no measure |
| `60LEG/OKH00600.TXT.gz` | SB 269 THIRD READING, with one member on CONSTITUTIONAL PRIVILEGE |
| `60LEG/OKH01000.TXT.gz` | HB 2260 VETO OVERRIDE WITHOUT EMER., May 29, 2025 |
| the other `60LEG/` files | THIRD READING roll calls spread across 2025 and 2026 |

The session was over when these were recorded, so no file changed while we watched. The tests
make the earlier states of the list from the recorded page, not from a second recording:

- the "before" list is the page with its newest rows taken out (the page as it stood before those
  votes were taken);
- a gap is the page cut to its five newest rows, as if the runner had been off while more than
  20 votes went by.

Last-Modified on `OKH01971.TXT` is 21:20:12 GMT, 12 seconds after the printed vote time (4:20 PM
Central), so the House writes each file as the vote closes.
