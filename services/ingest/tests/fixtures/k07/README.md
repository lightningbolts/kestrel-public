# K-07 fixtures

Recorded once on 2026-11-20 from the live sources (AGENTS.md rule 14). Tests never call a source. Each file is a verbatim copy, or a verbatim subset, of one payload as served.

| Directory | Source payload | What was kept |
| --- | --- | --- |
| `billstatus/feed-a.xml`, `feed-b.xml` | `https://www.govinfo.gov/rss/billstatus-batch.xml` | The feed's channel header with chosen items, unchanged. `feed-a.xml` has the batch of 2026-11-17 00:16 UTC (S. 650, H.R. 1945, H.R. 9613). `feed-b.xml` has that batch and the next four, including an empty batch (2026-11-19 04:13 UTC). |
| `billstatus/BILLSTATUS-119*.xml` | `https://www.govinfo.gov/bulkdata/BILLSTATUS/119/{type}/BILLSTATUS-119{type}{number}.xml` | Whole files for every bill in those batches, plus H.R. 4464 and H.R. 2347 (the bills behind the fixture roll calls). H.R. 2347 (540 KB) is stored gzipped. |
| `billstatus/BILLSTATUS-119hr9613.before.xml` | The H.R. 9613 file above | The same file without its 2026-11-10 action. It stands for the record before that action, for the change-detection test. |
| `house/roll001.xml`, `roll300.xml`, `roll326.xml`, `roll327.xml` | `https://clerk.house.gov/evs/2026/roll{NNN}.xml` | Whole files: a quorum call, a recorded vote on H.Res. 1530 (Aye and No), a vote to suspend the rules on H.R. 9640, and a vote on H.R. 4464 (401 Yea, 32 Not Voting). |
| `house/not-posted.xml` | `https://clerk.house.gov/evs/2026/roll999.xml` | The Clerk's HTTP 200 answer for a roll call that is not posted yet. |
| `senate/vote_menu_119_2.xml` | `https://www.senate.gov/legislative/LIS/roll_call_lists/vote_menu_119_2.xml` | The header and the entries for votes 267 to 272. |
| `senate/vote_119_2_*.xml` | `https://www.senate.gov/legislative/LIS/roll_call_votes/vote1192/vote_119_2_{NNNNN}.xml` | Whole files: 225 (nominations en bloc), 267 (an amendment to H.R. 2347), 268 (cloture on H.R. 2347), 269 (H.Con.Res. 93, rejected), 270 (passage of H.R. 2347), 271 and 272 (cloture and confirmation of nomination PN1272-4). |
| `senate/not-posted.html` | `https://www.senate.gov/legislative/LIS/roll_call_votes/vote1192/vote_119_2_00273.xml` | Recorded on the first live run: the HTML page "Roll Call Vote Unavailable" that the Senate served with HTTP 200 for a vote its menu already listed. |
