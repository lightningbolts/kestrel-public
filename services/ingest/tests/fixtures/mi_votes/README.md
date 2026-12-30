# Michigan roll-call fixtures (K-301, decision 0376)

Recorded once on 2026-11-30 on the archbox through `PoliteClient(FIXTURE_RECORDING_USER_AGENT)`
(the rule 13 User-Agent, robots.txt, one request per second; `legislature.mi.gov/robots.txt`
answers 404 and the site's Automated Data Collection Policy allows one request per second).
Gzipped as the site served them. Tests never call the site (AGENTS.md rule 14).

| File | What it is |
| --- | --- |
| `2026-SJ-06-23-056.htm.gz` | Senate Journal 56, June 23, 2026: roll calls 151 (SB 49) and 152 (SB 50). Production stored their rows run together ("Geiss Greene Hertel"), and the pinned scraper still did: this journal prints two members to a line in its opening roll ("Damoose—present Geiss—present") |
| `2026-SJ-06-17-054.htm.gz` | Senate Journal 54, June 17, 2026 (windows-1252): roll call 130 (SB 807), 20 to 18, laid out in four columns |
| `2026-SJ-06-25-058.htm.gz` | Senate Journal 58, June 25, 2026: roll call 159 (SB 536), whose "Nays—0" header sits in the middle of a table row, so one aye reads as a nay |
| `2024-HJ-12-13-086.htm.gz` | House Journal 86, December 13, 2024: roll call 511, whose rows production stored as "Witwer Xiong Young" and "Puri Rheingans Rogers" |
| `2025-SB-0049.html.gz`, `2025-SB-0050.html.gz`, `2025-SB-0536.html.gz`, `2026-SB-0807.html.gz` | The bill pages (`/Bills/Bill?ObjectName=...`) whose history lines link those journals and print each roll call's totals |
| `2025-HJ-06-05-054.htm.gz`, `2026-HJ-09-22-069.htm.gz` | House Journals 54 (June 5, 2025: roll call 143, HB 4135) and 69 (September 22, 2026: roll call 372, HB 4135), recorded on 2026-12-01 for K-360 (decision 0431). A House journal names only the Yeas and Nays; its opening roll names all 110 members |
| `2025-HB-4135.html.gz` | HB 4135's bill page, recorded on 2026-12-01: its history lines print roll calls 143 and 372's totals ("Roll Call #372 Yeas 101 Nays 2 Excused 0 Not Voting 7") |
| `expected.json` | What the patched pinned scraper reads from them: each roll call's counts and names, and roll call 511's names, and under `house_bills` (K-360) the House roll calls 143 and 372 with the members who did not vote |

`expected.json` was written by running `infra/openstates/tests/check_mi_votes.py`'s reader on
the pinned scraper with every patch in `infra/openstates/patches/` applied (`patch -p1
--forward --fuzz=0`), in a scratch checkout installed with the scrapers' own lock file.
`test_k301_mi_senate_cast_names.py` checks it against the journals' printed totals and own
member lists. `infra/openstates/tests/mi_votes/` holds a byte-for-byte copy of every file here
but this README, for the image build's check; the test fails if the two differ.

The K-360 entries (`house_bills`) were written the same way on 2026-12-01, with openstates 7 from
PyPI on Python 3.13 in a scratch venv instead of the scrapers' lock file; every earlier entry
was unchanged by it, and the image build checks all of them with the lock file's versions.
