# 0344 Connecticut reads only new or changed files

- Date: 2026-11-29
- Task: K-265. Follows decisions 0149 (change feeds and conditional GETs), 0150 (the FTP fetcher and MDTM), 0259 (the Connecticut fast adapter) and 0310 (runs give their slot back).

## Context

The owner wants every jurisdiction about 5 minutes fresh. In production, `ct-cga` live runs over the 3 days before 2026-11-29 averaged 8.4 minutes and 115 requests. The latest run had `requests` 43, `votes` 33, `count_failed` 2 and `events` 0.

The run log and the cursor show the cause. These were not repeat fetches. They were the first load's roll call queue draining. The 2026-11-28 19:05 UTC backfill listed 753 roll call PDFs. Decision 0259 has each run read up to 120 of them, so six runs of 120 followed, then one of 33 (6 × 120 + 33 = 753). That run emptied the queue (`vote_queue` is `{}`, `votes_done` holds 753). A roll call already in `votes_done` is never fetched again. A run took about 4.5 seconds per roll call: the FTP command plus the parse and the database commit.

Two pieces of waste remained in a steady run:

1. The CGA rewrites every `/pub/data/` CSV on the hour with the same bytes. Each moved MDTM caused a full read. When any file's time moved, the runner also read every file whose time had not moved (`LegislatorDatabase.csv` keeps its 2026-02-17 time), before it knew whether any bytes had changed.
2. A roll call whose casts did not add up was stored with its casts left out and `counts_match` false. It was then never read again, so a PDF the CGA corrected stayed wrong. Production holds 129 such roll calls out of 753.

`requests` also counted a conditional fetch as one request, though it is an MDTM plus a RETR. That understated the commands sent.

## Decision

- **No extra reads on an unchanged rewrite.** The runner fetches the files whose MDTM moved, then lists the two bill text folders. When every moved file and both listings match the stored SHA-256s, it updates the stamps and stops there. It no longer reads the files whose time did not move. Those are read only when some bytes changed, because the parse needs every file. Rules 3 and 4 are unchanged: whatever changed is stored raw before parsing, and nothing unchanged is stored.
- **Roll calls whose counts failed are checked again on a slower rotation.** The cursor's `vote_recheck` maps each such PDF to its MDTM time, the SHA-256 of the stored payload, and the time of its last check. Each run checks up to 6 of them (`RECHECK_PER_RUN`), oldest check first, and checks each one at most once a day (`RECHECK_AFTER`). A check whose MDTM has not moved costs one command. A PDF with the same bytes is not stored again. A corrected PDF is stored, parsed and written through `commit_bill_votes`. It leaves the rotation once its casts add up. Rule 9 still holds: a corrected roll call stores aye, nay and not voting as before. Rule 5 still holds: a roll call dated before the cursor's `since` day is written as history, with no event.
- **The rotation seeds itself.** A cursor from before this change has no `vote_recheck`. The first run reads the stored `ct-cga-votes` roll calls with `counts_match` false from `core.votes` once. Production's 129 roll calls each get one more read over about a day of runs (6 per run, hourly in session, daily out of it). After that each check is one MDTM.
- **`requests` counts FTP commands.** It now counts the MDTM and the RETR of a fetch separately. The login, `CLNT` and `QUIT` are not counted.

## Consequence

- A run with nothing new sends 7 FTP commands: five MDTMs, one per `/pub/data/` file, and one listing of each vote folder. That takes about 7 seconds at one command a second. Up to 6 more MDTMs are sent when rechecks are due.
- The first run after each hourly rewrite sends 13 when no bytes changed: five MDTMs, the four RETRs of the files whose time moved, two bill text listings, and two vote listings. That is about 15 seconds plus the transfer of the four CSVs.
- A new roll call PDF costs one RETR. A run in session with a few new roll calls ends in well under a minute.
- A first load of a new session's roll calls still drains at 120 PDFs a run, about 9 minutes each (decision 0259). Each such run gives its slot back under decision 0310.
- Not fixed here: why 129 of 753 roll calls fail the count check (17%). The recorded fixtures all add up, so that is a parser question for its own task.
