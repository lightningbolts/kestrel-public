# California pubinfo fixtures (K-109, decision 0160)

These were recorded once on 2026-11-26 on the archbox from `https://downloads.leginfo.legislature.ca.gov/`. Each request sent the rule 13 User-Agent, and requests were spaced at least 1.1 seconds apart. The host has no robots.txt (it answers 404), so every path is allowed. The same session checked that a conditional GET answers 304 with no body, both with the file's own ETag and with its Last-Modified. The recording used `python -m kestrel_ingest.adapters.ca_leginfo.record fetch` or curl with the same User-Agent and spacing.

The downloaded files (the incrementals up to 2.7 MB, the full dump 1.16 GB) were then cut with `record cut` to the bills below. A cut keeps only the `.dat` tables the adapter reads, and only those tables' rows for the named bills, plus the motions, the session's locations and the agendas those rows use. `manifest.json` lists each file's URL, ETag, Last-Modified, size and SHA-256 as downloaded, and its cut size. Tests serve each cut zip at its URL with the recorded ETag and Last-Modified, and never call the host (AGENTS.md rule 14). The snapshots from the cut full dump were checked equal to the snapshots from the whole dump for every bill.

| File | Last-Modified | What the cut holds |
| --- | --- | --- |
| `pubinfo_daily_Thu.zip` | Fri, 27 Nov 2026 05:23:45 GMT | The full dump of Thursday, November 26: every bill below |
| `pubinfo_Thu.zip` | Fri, 13 Nov 2026 05:20:03 GMT | AB 1039's bill row and whole history, with the veto on September 27 |
| `pubinfo_Fri.zip` | Sat, 14 Nov 2026 05:20:03 GMT | SB 16's bill row and whole history, with Approved and Chaptered on September 18 (no versions) |
| `pubinfo_Tue.zip` | Wed, 25 Nov 2026 05:20:04 GMT | ACR 38 resent unchanged |
| `pubinfo_Mon.zip` | Tue, 17 Nov 2026 05:20:04 GMT | None of these bills (an empty zip) |
| `pubinfo_Wed.zip` | Thu, 05 Nov 2026 05:20:04 GMT | None of these bills |
| `pubinfo_Sat.zip` | Sun, 11 Oct 2026 04:20:04 GMT | No bill rows; one committee agenda row |

These are the bills, chosen from a survey of the whole dump:

- SB 16 was signed and chaptered. Its record has committee and floor roll calls, a Senate vote taken "without reference to file", and a coauthor from the other house.
- AB 1039 was vetoed.
- ACR 38 is a concurrent resolution.
- HR 1 and SR 10 are simple resolutions.
- ABX1 1 (`202520261AB1`) is from Special Session 1.
- GRP 1 is not a bill and is skipped.
- AB 10 is dead.
- AB 100 has a failed concurrence vote.
- AB 1 has a hearing whose agenda lists no clock time.
- AB 1117 has a roll call whose member rows disagree with its summary (`count_failed`).

The cut full dump also holds the `.lob` bill XML that each kept `BILL_VERSION_TBL` row names in its `bill_xml` column (35 files, K-184, decision 0272). They were added from the same downloaded dump with `record lobs`, and are what `test_k184_ca_text_parse.py` and `test_k184_ca_text_db.py` read. The incrementals' cuts hold no XML.

`snapshots/` holds the parser's expected output for SB 16, AB 1039 and ABX1 1 (`BillSnapshot.model_dump(mode="json")`).

The Legislature keeps no history of a bill's rows. So the earlier state the database tests need is built inside `test_k109_ca_db.py`, not recorded. The "before" dump is the recorded full dump with every row dated September 10, 2026 or later taken out, and with SB 16's chapter cleared. It is served as `pubinfo_daily_Tue.zip` with Last-Modified Wed, 11 Nov 2026 05:23:00 GMT.
