# 0408 Senators' states in dashboard figures, and no bipartisan share without major parties

## Context

The second website review (2026-12-01) found two dashboard figures the job wrote wrong:

- /dashboards/us named "Rick Scott R" with no state. The panels' people facts (`_people_facts`
  in `panels.py` and `metrics.py`) take each member's place from the role's district, and a U.S.
  senator's role has no district (`district_id` is null; the seat is `seat_label`,
  "FL, Class 1").
- /dashboards and /dashboards/pr said "0% of the 1,687 bills" were bipartisan in Puerto Rico,
  where every sponsor is PNP, PPD, or another party, never a Democrat or a Republican. The share
  could never rise above zero. The district maps already leave this figure out and state the
  reason (`no_major_parties`, or `nonpartisan` when no member has a party, `maps.REASONS`,
  decision 0266); the dashboard panel did not.

## Decision

1. **Place.** `metrics.MEMBER_PLACE` gives a member's place: the district code, or for a role in
   `us-upper` the state before the comma in `seat_label`, as `ml.national_legislatures()` reads
   the sitting senators. Both people-fact writers use it. The stored shape is unchanged:
   `facts.people[<id>].district` is still a string or null, so the web shows "R-FL".
2. **No major parties.** The bipartisan panel first asks whether any of the session's matched
   sponsors (party on the day the bill was introduced, as the share counts it) is a Democrat or a
   Republican. When none is, and there are sponsors:
   - no `bipartisan_share` figure is written, for a chamber, both chambers, or a member;
   - the per-chamber `multi_sponsor` counts stay, since they are true;
   - the member ranking is left out, since it would rank by a share that is zero for everyone;
   - the panel's facts carry `reasons.bipartisan_share`: `no_major_parties` when some sponsor has
     a party label, `nonpartisan` when none has (Nebraska), the same values and test
     (`maps.LABELLED_PARTY`) as the district maps.
   The summary panel's `reasons.bipartisan_share` copies that reason, after `sponsors_unlinked`
   and `prime_only` and before `no_cosponsored_bills`. These are JSON facts, not a column, so no
   CHECK constraint or migration changes.

## Consequence

- Puerto Rico (and Nebraska) get no bipartisan percentage on the dashboard, the summary, or the
  national table; the national table shows "Nonpartisan legislature" for Nebraska as before
  (`nonpartisan()` in `NationalMap.tsx`). The web does not yet have words for
  `no_major_parties` in the national table (`COPY.stateBlank.reasons` and `COPY.missing`), so
  Puerto Rico's cell reads "Not loaded yet" until the web adds them (follow-up for the web).
- The hourly dashboard job (`python -m kestrel_ml.dashboards`, 41 past each hour) recounts each
  legislature on its next run with new inputs or on a new day, so production picks the change up
  within a day of deploy without a manual run.
