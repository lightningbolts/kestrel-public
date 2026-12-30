# K-305 fixtures

Recorded once on 2026-11-30 (UTC). No test calls a live source.

- `people/nv/`, `people/tn/`: member files from openstates/people (commit 6c96e494,
  2026-11-26), `data/nv/legislature`, `data/nv/retired`, `data/tn/legislature` and
  `data/tn/retired`. They are the members whose names production stores unlinked (Shelly
  Crawford, P.K. O'Neill, and the Tennessee members named Johnson, Powers, Stevens, White,
  Reeves and Beck), plus William Lamberth (House) and Ken Yager (Senate), whose family names
  only one member has. P.K. O'Neill's file itself carries the mis-decoded form
  `Philip P.K. O\xE2\x80\x99Neill` in `other_names`: the Open States Nevada scraper read the
  page's UTF-8 as Latin-1.
- `committees/nv/`: the six 2025 special session committees (`... Special`) and one regular
  session committee, from openstates/people `data/nv/committees` (same commit).
- `nv_nelis/36th2025Special/`: the NELIS Overview tab of seven bills of the 36th (2025) Special
  Session, from `www.leg.state.nv.us/App/NELIS/REL/36th2025Special/` through `PoliteClient`
  (robots.txt, 1 request per second). Six of them are sponsored by one of the six special
  session committees, each sponsor a link to `/Committee/<id>/Overview`; AB 1 (billKey 12981)
  by a regular session committee name. `manifest.json` maps each URL to its gzipped body.

The Nevada member forms "Michelee \"Shelly\" Cruz-Crawford" and "PK O’Neill" are read from the
K-135 fixtures (`fixtures/nv_nelis/83rd2025`).

No `os` sponsorship rows are recorded for Tennessee. The Open States database this box can
reach is the staging worker's, which this task may not touch; the per-session bulk CSVs now
need a login; the Plural Policy bill pages are gone; and the Tennessee General Assembly's
`robots.txt` disallows every robot. What the Tennessee `os` rows hold is read from the Open
States scraper's source (`scrapers/tn/bills.py`, its history from 2024-04-10 to 2026-10-26):
one or two sponsorships a bill, each `primary`, `entity_type = 'person'`, a bare family name,
no chamber, no organization, and a person id only where the Open States import resolved the
name. The tests build those rows as `sponsor_snaps` reads them.
