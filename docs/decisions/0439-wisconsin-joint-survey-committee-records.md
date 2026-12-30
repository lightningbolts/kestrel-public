# 0439 Read Wisconsin committee records of Joint Survey Committees

## Context

K-353 (decision 0424) reads each Wisconsin Record of Committee Proceedings for the members'
ayes and nays. Its heading pattern took "Committee on ...", "Joint/Senate/Assembly Committee on
...", or a name ending in "Committee". A Joint Survey Committee's record opens "Record of
Committee Proceedings Joint Survey Committee on Tax Exemptions Assembly Bill 461", which none of
those match, so `committee_record` raised `ShapeChanged` and the fill left the whole bill unread
on every pass. In the 2025 session this hit Assembly Bill 461 (document 1973890) and Senate Bill
454 (1973891). The Joint Survey Committees on Tax Exemptions and on Retirement Systems are both
named this way.

## Decision

The heading pattern accepts any run of capitalized words before "Committee on" (for example
"Joint Survey Committee on Tax Exemptions"). The name stored is the full heading name, and
`_names_committee` already matches it to the history row ("Report of Joint Survey Committee on
Tax Exemptions received, Ayes 5, Noes 4"), because a name that starts with "Joint " is never
mistaken for a chamber committee. Across the 23 recorded committee records, only the two Joint
Survey records change; every other record yields the same committee name as before.

## Consequence

The next `wi_legis.live --fill-casts` pass reads these bills' committee records and stores the
Joint Survey votes with members' names. No migration, no new source, and no change to events:
the fill is a backfill run (rule 5).
