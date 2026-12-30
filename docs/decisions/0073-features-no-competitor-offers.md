# 0073: Features no competitor offers

## Context

On 2026-11-22 the owner asked for features that lobby firms, advocacy groups, and citizens would
use, that StatePulse lacked, and that no incumbent offers. A survey of public product pages,
help centers, and press releases covered Quorum (which bought Capitol Canary and retired
GovPredict), FiscalNote (PolicyNote, CQ, VoterVoice), Plural, BillTrack50, LegiScan, State
Affairs Pro, Bloomberg Government, POLITICO Pro, and Muster.

Table stakes every one has, and Kestrel already has or plans: 50-state and federal tracking,
alerts, AI summaries and version comparison, similar bills, legislator records, hearing
calendars, shared workspaces with positions, reports, and some passage score. Kestrel does not
plan a stakeholder CRM, grassroots campaigns, regulation tracking, or a mobile app for v1
(section 1 non-goals).

The technical spec also had no section 18, though K-24 and the schema cite it.

## Decision

- Technical spec section 18 now exists. Part A states the K-24 features with a check for each.
  Part B lists eleven features (B1 to B11) that the survey found in no competitor's public
  material, each built only from data Kestrel already collects or the workspace's own records.
- Each part B feature is one task, K-62 to K-72, in a new phase 5 of `docs/TASKS.md`, after K-24,
  which most of them need.
- B9 (pre-session agency request legislation) needs a new source. It waits for the owner's
  approval under rule 1.
- B2 (lobbying report helper) fills the state's report fields for export. Kestrel never files a
  report for a user.
- B6 (money next to votes) names PACs only and says the data shows giving, not cause.
- The section 2 source table now lists the four Washington sources that section 18 uses (CSI,
  OFM, the RCW, and the PDC), which the schema and the data accuracy statement already named.
- The spec's `core.session_deadlines` is renamed to `core.session_cutoffs`, the table the schema
  has.

## Consequence

- The survey read public pages only. Several pages blocked fetching, so a competitor may ship a
  feature behind its sign-in. Re-check before using "no competitor offers" in sales material.
- Forecast accuracy is not listed as new. Section 9 already requires a published accuracy score,
  and the survey found no competitor that publishes one, so it stays a selling point of M1 and M2.
- Most part B tasks depend on K-24's Washington data. They cover Washington first, then states
  whose sources give the same records.
