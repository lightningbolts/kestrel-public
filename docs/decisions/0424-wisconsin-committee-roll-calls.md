# 0424 Wisconsin committee roll calls from the committee records

- Date: 2026-12-01
- Task: K-353. Builds on decisions 0014 (source precedence), 0164 (the Wisconsin fast adapter),
  0267 (casts linked by name), 0355 (Wisconsin incremental starts) and 0092/0369 (free sources).

## Context

The completeness audit of 2026-12-01 found that most Wisconsin roll calls of the 2025 session
have counts and no member names: Assembly 322 of 1,082, Senate 259 of 1,249. The fast adapter
(`wi-legis`) reads every floor roll call from its own page with every member's position, and
those all have casts. Each chamber's vote list held about 300 floor roll calls a chamber
(2026-11-27), so the rest are not floor roll calls.

They are committee votes. The Open States Wisconsin scraper makes a vote of every history line
that holds "Ayes" and a link, and for a committee line it takes the journal link: "Report passage
recommended by Committee on Education, Ayes 8, Noes 5", "Report Assembly Amendment 1 adoption
recommended by Joint Committee on Finance, Ayes 15, Noes 0", "Public hearing requirement waived
by committee on Senate Organization, ..., Ayes 3, Noes 2". It files each one under the house of
the history line, dated the line's date, with its two counts and no names. Our loader stores it
as a roll call of that chamber, with no committee. Because `wi-legis` had no copy of these
votes, the precedence rule kept Open States' copy.

The Legislature names the members. Each proposal page links a "Record of Committee Proceedings"
(ROCP) for each committee the bill went to (`/2025/related/records/assembly/education/1900584`).
For each executive session it gives every motion and who voted aye and no: "Moved by
Representative Penterman, seconded by Representative Duchow that Assembly Bill 3 be recommended
for passage. Ayes: (8) Representative Kitchens; Representatives Mursau, ... and Brill. Noes: (5)
Representatives Goeben, ... and Sheehan. PASSAGE RECOMMENDED, Ayes 8, Noes 5". The link's label
gains the report's date when the committee reports ("AB3 ROCP for Committee on Education On
2/17/2025"). robots.txt (checked 2026-12-01) does not disallow `/<year>/related/`.

## Decision

1. **Read the records.** A bill read fetches each committee record its page links, at 1 request a
   second, stored raw before it is parsed (rule 3). A record already stored is read from the raw
   store when its link's label is the one it had then; a changed label (the report's date added)
   fetches it again. A record the site does not serve (an HTTP error) is left out and counted in
   `records_missing`; the bill is written without its committee votes instead of failing.
2. **Which motions.** A motion becomes a vote only when the bill's history reports it: the first
   history line, in order, of the same committee (the Assembly or Senate committee in that house,
   or the joint committee in either), with the same ayes and noes and no floor roll call link. So
   each one is the roll call Open States stored. A motion the history does not report (one the
   committee did not report, or a failed amendment in committee) is not stored; see the
   consequences.
3. **The vote.** Source key `rocp<document id>.<motion number>` (`rocp1900584.1`). The chamber is
   the history line's house, the committee is left to the committer (the bill's last referral in
   that chamber, decision 0308), motion kind `committee`, threshold `majority_committee`, record
   kind `roll_call`, reported counts `aye` and `nay`, result pass when the ayes outnumber the
   noes. The motion is the history line's words without the counts. The casts are the printed
   family names ("Kitchens", "J. Jacobson"), linked to members by name (decision 0267). Names that
   do not add up to the printed count are left out and the vote fails the count check (spec
   section 15), so a person sees it.
4. **The date.** The vote is dated the history line's date, the day the report was entered with
   its tally in the journal, and not the executive session's date in the record (February 13 for
   AB 3's report of February 17). That is the date Open States gave its copy, and the committer
   matches two sources' copies of a roll call by chamber, date, ayes and nays (decision 0014). With
   the session's date, `wi-legis` would store a second copy beside each counts-only one instead
   of taking it over.
5. **Taking over.** `wi-legis` is Wisconsin's primary source, so its named copy takes over the
   counts-only copy: that row is marked removed and points at the new one (`replaced_by`), and no
   second `vote.recorded` is written.
6. **The reload.** `python -m kestrel_ingest.adapters.wi_legis.live --fill-casts [--dry-run]` is
   a `backfill` run (no events, no deliveries, rule 5). It reads again every bill of the cursor's
   biennium with a standing roll call that has no casts, parsing its page even when the bytes are
   the ones last committed, and fetches its committee records. It saves its progress every 20
   bills and keeps the bills it read in the cursor (`filled`), so a stopped fill resumes and a
   second fill reads nothing. `--dry-run` lists the bills and fetches nothing. It needs the
   adapter's first backfill to have finished.
7. **Testimony names.** A record also lists the people who appeared or registered at a hearing.
   The record is stored raw as served (rule 3); the parser reads only the motions, and no table
   holds those names (rule 11).

## Consequence

- Every Wisconsin committee vote that the history reports and a linked record names gets its
  casts, and the floor roll calls are unchanged. On the eleven recorded bills, every reported
  committee tally with a linked record matched (20 votes), and each one's casts add up.
- Two kinds of history tally have no published names and stay counts-only: Senate Organization's
  hearing waivers ("Public hearing requirement waived by committee on Senate Organization ...,
  Ayes 3, Noes 2", a paper ballot with no record on the bill's page), and "Report of Joint Survey
  Committee on Tax Exemptions received, Ayes 9, Noes 0". They remain in the audit as roll calls
  without casts.
- A joint committee's vote is filed under the house of its history line, as Open States filed it.
  Its members of the other house (the senators on the Joint Committee on Finance, for an Assembly
  bill) keep their names but are not linked to a person, because the name link looks in the
  vote's chamber. Wisconsin has no joint chamber row.
- A committee vote is dated the day of the report, which can be some days after the executive
  session.
- Motions the history does not report are not stored. A later task could store them dated by
  their session, once the committer can match a primary's copy to a secondary's on another date.
- Each bill read costs about one or two more requests the first time (2,749 proposals, so about
  4,000 records on a full reread), and then only when a record's link changes.
- After the merge, production needs one run on the worker, under the adapter's lock:
  `--fill-casts --dry-run`, then `--fill-casts`.
