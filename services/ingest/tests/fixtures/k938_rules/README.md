# K-938 rules fixtures

Recorded once from `https://lawfilesext.leg.wa.gov/law/` on 2026-12-22 with the fixture User-Agent
`Kestrel/0.1 (+https://github.com/lightningbolts/kestrel)`, at 1 request per second (robots.txt
there is a 404). `manifest.json` maps each file to the URL it was read from. Tests never call the
source (rule 14).

- WAC: the root listing, Title 16's listing and its heading folder's listing, the first 4 KB of the whole-title file (a ranged read,
  as the loader does), chapter 16-104's listing, chapter file (its section table and the sections
  it repealed), and all 18 of its section files; chapter 173-219's listing and section 330 (tables);
  sections 16-750-011 (about 100 KB, one long table) and 16-750-170.
- Register: the root and 2026 listings, issue 26-24's listing and table of contents, the agency
  table (`AgencyWac.htm`), and filings of every kind: preproposal 26-24-065, proposed 26-24-057,
  -041, -049, -052, -064, -092, supplemental (continuance) 26-24-058, expedited 26-24-035,
  emergency 26-24-096, permanent 26-24-033, withdrawals 26-17-073 and 26-20-092, notice of public
  meetings 26-24-005, and other filings 26-24-117 (an agenda) and 26-24-059 (a notice of appeal).

Hand-made "after" files for the change tests (not from the source):

- `wac-chapter-16-104-after.html`: 16-104-140 no longer listed, 16-104-150 and the chapter file
  with new stamps.
- `wac-16-104-150-after.htm`: one sentence of 16-104-150 reworded.
- `wac-16-104-after.htm`: 16-104-140 moved from the section table to the repealed sections.
- `wsr-2026-24-after.html`: 26-24-057 with a new stamp.
- `wsr-26-24-057-after.htm`: 26-24-057's hearing moved from January 6 to January 8, 2027.
