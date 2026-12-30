# New Mexico Legislature fixtures (K-147)

Recorded once from `https://www.nmlegis.gov` on 2026-11-30 UTC by
`python -m kestrel_ingest.adapters.nm_nmlegis.record` (AGENTS.md rule 14), with the decision 0003
recording User-Agent at 1 request per second. `manifest.json` lists each file's URL, HTTP status,
size and SHA-256. The tests never call the site.

The 2026 Regular session (January 20 to February 19), recorded after the Governor's deadline. The
twelve measures cover the budget, with a committee substitute, a Senate amendment and a
concurrence (HB 2); a bill folded into it (HB 3); a bill never printed (HB 5); an enacted bill
with three failed Senate floor amendments (HB 9); a pocket veto (HB 96); a bill that failed in the
Senate (HB 103); a veto (HB 153); a Senate bill that died on the Senate floor (SB 18); an enacted
Senate bill whose Senate roll call is filed by number (SB 96, `010.084.PDF`); a failed
concurrence (SB 100); a constitutional amendment (HJR 1); and a memorial (HM 1).

| File | What it is |
| --- | --- |
| `form.html.gz` | The Legislation Listing's search form (`endpoints.LIST`), the postback's request token |
| `list-2026.html.gz` | The runner's postback for the 2026 Regular session: all 812 measures with their action strings (`endpoints.list_form`) |
| `folder-votes.html.gz`, `folder-final.html.gz` | The two folder listings the runner reads (`endpoints.FOLDERS`) |
| `folder-bills-house.html.gz`, `folder-bills-senate.html.gz`, `folder-Amendments_In_Context.html.gz` | Version folders recorded before the runner stopped listing them (decision 0382); kept as a record, read by no test |
| `bill-<id>.html.gz` | Each fixture measure's page (`endpoints.bill`) |
| `vote-<file>.gz` | 27 roll call PDFs: each one filed under a fixture measure's name, and the four filed by number |
| `expected/bills.json` | The parsed snapshot of each measure (91 actions, 20 roll calls, 30 versions), checked by hand against the pages |

`tests/fast/test_k147_nm_nmlegis_db.py` serves these files at the runner's own URLs, cut to the
end of a day: a page loses the actions, texts and messages dated later, a folder listing loses
the files modified later, and the listing keeps the fixture measures, each row's action string
marked with how many actions its page then shows.

To record again, run the recorder into a new directory, compare, and re-check
`expected/bills.json` by hand. Never regenerate the snapshot without reading the diff.
