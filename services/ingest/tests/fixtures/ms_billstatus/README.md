# Mississippi fixtures (billstatus.ls.state.ms.us)

Recorded once from the official source, with `PoliteClient`, the fixture-recording User-Agent,
and 1 request per second. The site has no robots.txt (it answers 404). Tests read these files
and never call the site (AGENTS.md rule 14).

## 2025/HB0002.xml

Recorded on 2026-11-25: `https://billstatus.ls.state.ms.us/2025/pdf/history/HB/HB0002.xml`, the
history of 2025 HB 2. Its last action is "(H) Died In Committee", the case decision 0108
covers. The Open States Mississippi scraper reads the same file, strips the "(H)" chamber mark,
and gives "Died In Committee" no classification (its "Died in Committee" prefix rule is case
sensitive).

## K-124 (decision 0165)

Recorded on 2026-11-26 and 2026-11-27 with

    uv run python -m kestrel_ingest.adapters.ms_billstatus.record <out> 2026 HB1 HB2 ...
    uv run python -m kestrel_ingest.adapters.ms_billstatus.record <out> 20261E

- `sessions.htm`: the sessions page.
- `<session>/allmsrs.xml.gz`: the session's change list, gzipped by the recorder (2026: 4,116 measures,
  Last-Modified "Mon, 22 Jun 2026 15:56:51 GMT"; 20261E: 8 measures, "Fri, 17 Jul 2026 22:17:11
  GMT").
- `<session>/history/<T><nnnn>.xml`: 19 histories of 2026, chosen to cover each measure type and
  each end (signed, vetoed, partly vetoed, law without signature, died, tabled), and all 8 of
  20261E.
- `<session>/votes/<house|senate>/*.pdf`: every roll call those histories link to, 35 in all.
  The House PDF linked from HB 1653's 04/15 veto action answered 404 and is not here; the tests
  serve a 404 for it.
- `expected/snapshots.json`: every recorded measure's BillSnapshot. Rewrite it with
  `KESTREL_WRITE_SNAPSHOTS=1` after a deliberate parser change.

The recorder found that a conditional GET with `If-Modified-Since` answers 304, and one with the
ETag answers 200 (the ETag changes on every request).

The database tests make two things from these files. They cut the 2026 list down to the 19
recorded measures. For the change test they make a before state of 20261E SB 2001: its history
cut after "07/16 (H) Title Suff Do Pass", with the list showing that action and an earlier
stamp. Both are made in the test from the real files.
