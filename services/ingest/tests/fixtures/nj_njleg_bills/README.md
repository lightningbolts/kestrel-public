# New Jersey bill fixtures (pub.njleg.gov, K-117)

Recorded once from the archbox on 2026-11-27 (decision 0157), under the rule 13 User-Agent:

- `DB2026_TEXT.zip`: the legislature's text database,
  `https://pub.njleg.gov/leg-databases/2026data/DB2026_TEXT.zip`, as served at 06:02:27 UTC
  (ETag `"ae7026e1347edd1:0"`, 1,466,105 bytes). The full file was fetched once with curl
  (`curl -A <the Kestrel User-Agent>`) and cut down with
  `python -m kestrel_ingest.adapters.nj_njleg.bills_record cut <full zip> DB2026_TEXT.zip <bill> ...`
  to 41 bills: the 37 below, plus A425, A3389 and S4866 (acted on or introduced on
  2026-11-23, the last session day in the file) and A796 (enacted, P.L.2026, c.32). The cut
  keeps each kept row byte for byte, in the file's own order, and the COMMITTEE and ROSTER
  tables whole.
- `DB2026_TEXT.0702.zip`: the next hourly rebuild, served at 07:02:28 UTC (ETag
  `"da5f74433d7edd1:0"`), recorded with `bills_record fetch` and cut to the same 41 bills. Of
  the tables in the full file only LEGBIO.TXT (the member biographies, which the runner does not
  read) differed from the 06:02 file, so the cut copy holds the same rows in a new zip.
- `history-<bill>.json.gz`: the site's own history of 37 bills, the `billHistory` API answer
  behind each bill page (`https://www.njleg.state.nj.us/api/billDetail/billHistory/<bill>/2026`),
  gzipped. Recorded with `python -m kestrel_ingest.adapters.nj_njleg.bills_record history`. The
  bills were picked so that every action code in the 2026 file appears in at least two of them
  where the file has two: A1715 A2401 S2260 S2368 A4015 SCR135 SCR137 A4085 S4477 S1193 A3381
  SCR54 SCR96 A130 A132 A280 A407 A2188 A4071 A4523 A5327 S4513 S1385 S4514 SR18 SR85 S3219
  S2994 ACR152 AJR168 A954 A1406 A2106 A2305 A2457 A3261 A3604.

The change-detection test builds its "before" file from `DB2026_TEXT.zip` by taking out the
history rows of 2026-11-23 and the bill introduced that day (S4866), because the 07:02 rebuild
changed no bill table and the legislature did not sit that night (Thanksgiving). Tests answer the
site's URLs from these files and never call the site (AGENTS.md rule 14).
