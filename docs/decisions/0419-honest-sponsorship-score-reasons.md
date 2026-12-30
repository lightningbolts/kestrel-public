# 0419 The true reason a chamber or state has no sponsorship score

## Context

The district map's "Why some chambers have no score" list and the national map's unshaded-state
list (decisions 0266 and 0270) gave two reasons that were not true for some legislatures, found in
the owner's review of 2026-12-01. `maps.score_reasons` said `sponsors_unlinked` ("Bill sponsors
are stored, but not yet matched to legislators") whenever no sponsor row had a person, so Arizona's
57th Legislature, 2nd Regular Session, with 2,190 bills and not one sponsor row, read as unmatched
sponsors. It said `prime_only` whenever the session had no `cosponsor` row, so Idaho 2026, where 797
of 818 primary sponsor rows are committees and some bills list two legislators as joint primaries,
read as a source that lists only one sponsor. `metrics.summary_reasons` used the same two facts for
the states.

## Decision

1. **`no_sponsors`.** The bill session has bills but no standing sponsor row. It is tested before
   `sponsors_unlinked`.
2. **`committee_sponsors`.** More than half of the session's standing primary sponsor rows have no
   person and are a committee: `entity = 'committee'` or a `committee_id`. That class is the sponsor
   matcher's own committee test (`legislators.body_kind`, decision 0306), stored on the row, so the
   dashboard job adds no word list of its own. For every sponsorship measure (bipartisan
   cosponsorship and the activity measures) it is tested right after `no_sponsors`, so it comes
   before `sponsors_unlinked`, the passed-bill reasons (`no_passed_bills`, `no_sponsored_bills`) and
   `prime_only`. Before `sponsors_unlinked` because a session whose sponsors are all committees has
   nothing left to match; exactly half is not more than half.
3. **`prime_only`** only when no bill in the session has two or more standing sponsor rows of any
   kind, joint primaries and committees included. Otherwise the reason is `no_cosponsored_bills`.
4. **The states.** `summary_reasons` tests the same three facts in the same order for
   `bipartisan_share`; `median_days` keeps `no_passed_bills`. Both functions read the facts through
   one SQL fragment, `maps.SPONSOR_ROW_FACTS`.
5. **Words.** The chamber and state sentences for the two new reasons are Neon's (Gemini), applied
   verbatim in `apps/web/lib/map/copy.ts`; `ScoreReason` and `SCORE_REASONS` list the new keys.

## Consequence

Arizona's chamber maps and state row say no sponsors have been loaded; Idaho's say its bills are
mostly sponsored by committees. A legislature whose bills list joint primary sponsors reads
`no_cosponsored_bills`, and the national table counts its multi-sponsor bills as zero instead of
"Prime sponsors only". The coverage job (`coverage/job.py`), the national table's cell words and the
audit dry run (`dashboards/audit.py`) do not know the two new codes yet: the coverage report prints
"The district map says: <code>." and the table cell says "Not loaded yet" until a follow-up task
gives them a place.
