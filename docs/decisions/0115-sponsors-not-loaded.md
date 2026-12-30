# 0115: Sponsor counts that are not loaded, and links behind member counts

## Context

The live-site user test of 2026-11-25 (F-04) found New Jersey members on `/people` showing
"0 bills sponsored" as a link, while New Jersey has 11,504 bills. The sponsor rows exist, but
none is linked to a member yet (decision 0102 links them by member id, person id, or a unique
name, and the link passes run with each Open States live run). A 0 there is not a count: it is
a load that has not finished. Neon's review (N-05) also found that the cosponsored count had no
link and printed 0 for a count the job had not made. The spec says every number links to the
bills behind it (AGENTS.md section 8) but says nothing about a count whose records are missing.

## Decision

- A legislature's sponsor records are **not loaded** when its newest session that has bills has
  at least one bill, and no sponsor row of that session's bills names a member
  (`core.bill_sponsors.person_id` is null on every row, or there are no rows). A legislature with
  no bills at all is left out: its pages already say it has no bills. The check is
  `sponsorsNotLoaded` in `apps/web/lib/data/people.ts`, read from `core` with indexes, behind the
  shared page cache.
- On `/people`, a member counted with 0 sponsored and 0 cosponsored in such a legislature shows
  "Sponsors not loaded" with the note "Sponsor records are not loaded for this session yet."
  (Neon's words) instead of the two counts. A member with any count keeps
  it: those are real bills from a session whose sponsors are linked. A member the activity job
  has not counted shows "Not counted yet", as before, and a missing count is never printed as 0.
- On a member's page and in the side panel, a member with no sponsored bills in such a
  legislature reads "Sponsor records are not loaded for this session yet." (Neon's words)
  instead of "No bills with this member as prime sponsor."
- The cosponsored count links to `/bills?sponsor=<id>&role=cosponsor`, a new "Cosponsor" choice
  of the bill list's Sponsor role control (Neon's words; the sentence says "cosponsored by"). It
  lists exactly the bills the count counts: rows of kind `cosponsor`, not removed, on bills not
  removed, in every session, the same rule as `kestrel_ml.members`.
- Each score on a member's page links to the voting record of the scores' session: Missed votes
  to Not voting, Voted with party to Broke with party, the voting spectrum score to Aye or Nay
  (the roll calls it is fitted on), and the bipartisan cosponsor share to the member's sponsored
  bills.

## Consequence

- Once the sponsor link pass of decision 0102 links any sponsor row in a legislature's newest
  session, its members show counts again with no deploy. The pass runs at the end of every Open
  States live run (`infra/cron/crontab`, `scheduled-all.sh` hourly), and the counts refresh with
  `kestrel_ml.members` each hour.
- A legislature where only some rows are linked (California and Illinois while their sponsors
  load) shows partial counts, not "not loaded". That is the expected state of a load in progress.
