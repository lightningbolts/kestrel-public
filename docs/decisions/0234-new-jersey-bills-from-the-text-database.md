# 0234: New Jersey bills and actions come from the legislature's hourly text database

- Task: K-117
- Date: 2026-11-26
- Builds on: decisions 0149 (fast adapter survey, section 1 and the NJ row), 0150 (the shared
  fast adapter framework), 0151 (survey amendment: "the DB zip is hourly"), 0096 (New Jersey
  roll calls), 0014 (source precedence), 0092 (free official sources)
- Approval: the owner approved the decision 0149 build order on 2026-11-26 and chose to build
  every adapter in parallel, one session per task. This task is one of them.

## Context

Open States reads New Jersey from the legislature's bill database once per scrape, about every
6 hours. Decision 0149 names `DB<year>.zip` (175 MB) as the fast source, read behind a HEAD
check. When it was recorded on 2026-11-27 the zip held one Microsoft Access file, `DB2026.mdb`
(911 MB unzipped). Reading it would need an Access reader on the worker. The same folder,
`https://pub.njleg.gov/leg-databases/2026data/`, also holds `DB2026_TEXT.zip` (1.5 MB). It holds
the same tables as CSV text (MAINBILL, BILLHIST, BILLSPON, BILLWP, BILLSUBJ, COMMITTEE, ROSTER,
and others), and its Last-Modified is the same as the large zip's, four seconds later. The host
answers a conditional GET (If-None-Match or If-Modified-Since) with 304. `robots.txt` (served
from `njleg.state.nj.us`) allows every path. The source is free, needs no key, and is the
legislature's own (decision 0092).

BILLHIST stores each action as a code (`INT 1RA REF ATR`) and a comment (`(74-0-0)`,
`P.L.2026, c.32.`). The legislature's bill pages show the code expanded
("Introduced, Referred to Assembly Transportation and Independent Authorities Committee"). Open
States expands the codes with its own table, in different words ("Introduced in the Assembly,
Referred to ..."). Rule 22 keeps that GPL table out of Kestrel, and the two wordings can never
hash alike, so the action hash cannot remove the duplicates between the two sources
(decision 0014).

## Decision

1. **Source.** A new runner, `python -m kestrel_ingest.adapters.nj_njleg.bills_live`, reads
   `DB<year>_TEXT.zip` for each open Legislature (its two years and the January after them;
   `<year>` is the Legislature's first year). The large `.mdb` zip is not read. It lives in the
   `nj_njleg` package beside the vote reader (decision 0149, section 1, rule 5). The vote reader
   (`nj_njleg.live`, decision 0096) is unchanged and still owns the floor roll calls. The module
   is `bills_live`, not `live`, because `live` is already the vote reader's cron entry.
2. **Names.** The runner's adapter, cursor, raw object source, and snapshot source are all
   `nj-njleg-bills`. It is New Jersey's entry in `fast.registry`, so `precedence.PRIMARY_SOURCE`
   names it New Jersey's primary source. `nj-njleg` stays the roll call source. Keeping the names
   apart means a bill snapshot with no votes never retires the vote reader's roll calls.
3. **Polling.** Each cron start sends one conditional GET for each open Legislature. A 304
   writes only the run log (rule 4). A 200 whose bill tables hash the same as the last file's also
   writes nothing. The 07:02 UTC rebuild on 2026-11-27 was one: only LEGBIO (the members'
   biographies, which the runner does not read) had changed. A changed file is stored raw before it is parsed
   (rule 3). A bill is committed only when its snapshot hash differs from the one the cursor
   holds, so an hourly file with a handful of changes writes a handful of bills.
4. **Action wording.** Each action's description is the legislature's own wording: a fixed
   expansion of the code (`bills.ACTION_CODES`), with the committee's name from COMMITTEE, then
   the comment. Every code in the 2026 file has an expansion. The tests check the expansions
   against the site's own `billHistory` answers for 37 bills, which were picked to cover every
   code at least twice. A code the table lacks keeps its raw text, gets no classification, and
   is counted (`unknown_action_rows`), so a new code shows up in the run log and is not dropped.
5. **Classifications.** These are Open Civic Data classes, for the stage machine.
   - `APP` ("Approved P.L.2026, c.32.") is `executive-signature` and `became-law`, and
     `APP W/LIV` also gets `executive-veto-line-item`.
   - An absolute veto (`AV R/S`, `AV R/A`) is `executive-veto`.
   - A conditional veto (`CV R/S`, `CV R/A`) gets no class. It returns the bill with the
     Governor's recommendations, and the houses can concur and send it back, so it is not a
     final veto, and the stage machine would hold a vetoed bill short of law.
   - `FSS` (filed with the Secretary of State), `COMB/W`, `MOTION`, and the desk copies get no
     class.
6. **Other fields.**
   - The title is the Synopsis, and the short title is the Abstract.
   - The session law is `P.L.<PamphletLaw>, c.<ChapterLaw>`.
   - Sponsors come from BILLSPON. Withdrawn sponsors (Status W) are left out. A sponsor's
     chamber comes from ROSTER when the printed name matches one member.
   - The versions are the bill texts in BILLWP: introduced (I), reprints (R, RS), committee
     substitutes (ACS, SCS), and the chapter law (PL). Each one's HTML URL is
     `https://pub.njleg.gov/Bills/<year>/<folder>/<name>.HTM`. Statements, fiscal estimates,
     and messages are documents, not versions.
   - Committees are named on each action by `committee_ref`, which the committer matches one to
     one (decision 0118). The runner creates no committees, so it never duplicates Open States'
     committees.
7. **The primary owns the actions (`FastAdapter.owns_actions`).** For a jurisdiction whose
   primary source sets this flag:
   - a secondary source (Open States) writes no actions to a bill the primary holds. It still
     fills empty bill fields.
   - the primary's first write of a bill another source wrote first retires that source's action
     rows, with no event.
   - an action the primary adds that is dated no later than the newest retired row records no
     `action.added` and no stage event, because it was announced already in the other source's
     words.

   Without this rule, every New Jersey action would appear twice in different words, and each
   new one would alert twice. Only New Jersey sets the flag now. A later adapter whose wording
   differs from Open States' sets it too.
8. **Sessions.** When core has no row for the Legislature yet, the runner adds it (`'222'`,
   "222nd Legislature", regular, starting on the second Tuesday of January of its first year,
   N.J. Const. art. IV, s. I, par. 3). Its own bills are then the first 222nd bills in core.
   Open States finds the same row by identifier.
9. **First run and retries.**
   - The first read of a Legislature is a backfill run: no events and no deliveries (rule 5).
   - The backfill saves its progress every 500 bills. A stopped backfill starts again as a
     backfill, reads the whole file, and skips the bills it wrote already.
   - A bill that fails is logged in the run's errors, and the file's validators are dropped, so
     the next start reads the file again and retries the bill. A bill that failed in the
     backfill is written silently when it later succeeds.
10. **Freshness and cron.**
    - The target is 1 hour in session (`ingest.freshness_targets`, spec section 5).
    - The legislature rebuilds the file at about two minutes past each hour. The cron line runs
      at nine past, so a new action reaches `core.bill_events` well within the hour.
    - The line is in `infra/cron/crontab`, commented out until the owner turns it on
      (decision 0149, section 1, rule 8).

## Consequences

- New Jersey bills reach Kestrel within about 10 minutes of the legislature's hourly rebuild,
  instead of up to 6 hours. They carry the legislature's own action wording, the same words the
  bill pages show.
- Open States keeps running for New Jersey as the backstop for empty fields. It no longer adds
  New Jersey actions to a bill this runner holds, and its existing action rows on those bills
  are retired as each bill is taken over.
- The 221st Legislature (2024-25) is closed and is not read. Its bills keep Open States' rows.
- Still needs a live run, which cannot happen until the worker is back and the owner turns on the
  cron line:
  - the first backfill of the 222nd against production (about 11,600 bills);
  - the takeover of whatever 222nd bills Open States wrote first;
  - a measured lag from a rebuild's Last-Modified to the event in `core.bill_events`.
