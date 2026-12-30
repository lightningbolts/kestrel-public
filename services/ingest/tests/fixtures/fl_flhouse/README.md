# Florida fast adapter fixtures (K-128, decision 0168)

These fixtures were recorded once on 2026-11-26 and 27 from the archbox, at 1 request per second with the rule 13 User-Agent. The command was `python -m kestrel_ingest.adapters.fl_flhouse.record <dir> --bills ... --citators 2026D 2027 --senate 2026/967`.

- flhouse.gov sets no `Crawl-delay`, and every page recorded here is allowed by its `robots.txt`.
- leg.state.fl.us serves the citators.
- One flsenate.gov page was recorded only to compare its action wording.

`manifest.json` gives each file's URL, media type, ETag, and Last-Modified. Tests read these files and never call the sites (AGENTS.md rule 14).

| Files | What they are |
| --- | --- |
| `bill-84422` to `bill-84427` | The 2026D special session: SB 2D, SB 4D, SB 6D, HJR 23D, SB 8D, HB 1D (the congressional map, passed April 29, 2026) |
| `bill-84455` to `bill-84471` | The 2027 Regular Session as filed by 2026-11-26: SB 12 to SB 44 |
| `bill-84472` to `bill-84474` | Organization-session resolutions (2026O), which the adapter skips |
| `bill-84475` to `bill-84480` | Ids that name no bill: the site answers 302 to the site map, recorded after the redirect |
| `bill-83030`, `bill-83593`, `bill-84421` | 2026: CS/CS/SB 536 (committee sponsors, agenda lines), CS/HB 967 (both chambers, two roll calls, three versions), SR 1816 |
| `vote-<VoteId>` | Every floor roll call those pages link (`floorvote.aspx`) |
| `committee-vote-75262`, `-75508`, `-77151` | The House committee roll calls of CS/HB 967 (2026) and HB 1D (`billvote.aspx`), recorded 2026-12-01 for K-357 |
| `2026D-senhist.pdf`, `2026D-hsehist.pdf` | The 2026D citators (final, September 17, 2026) |
| `2027-senhist.pdf`, `2027-hsehist.pdf` | The 2027 citators of 2026-11-26. The House one says "No Data Available" |
| `senate-2026-967.html` | flsenate.gov's page for HB 967 (2026), the wording Open States reads |

The House pages keep no history, so the tests make the earlier states they need from these files instead of recording them. `as_of` in `tests/fast/test_k128_fl_flhouse_db.py` takes out the history rows and floor votes after a time. For example, the 2026D pages as they stood at 11 PM Eastern on April 28, 2026 are the recorded pages with every later line taken out. The ids past 84427 are answered with the site map, meaning not yet filed on that day. Bill versions are left as recorded. The 2026D citators are the final ones, so a test that needs a changed citator block changes the stored digest instead.
