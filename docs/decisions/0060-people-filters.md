# 0060 People directory filters and sorts

## Context

StatePulse's legislator list could be searched and sorted by activity. Kestrel's `/people` list
(decisions 0039 and 0055) searched names only, listed sitting members only, and sorted by name,
district, or tenure. K-50 asked for search over name, district, and committee; a committee filter;
sorts by bills sponsored, bills cosponsored, and recent activity; a sitting or former filter; and
every setting in the address. AGENTS.md rule 25 forbids counting on open, and the former listing
is too slow to work out live (2.5 s on production data).

## Decision

1. **Precomputed table.** `ml.member_activity` holds one row per person: the seat the directory
   lists (`listed_role_id`: the current seat, else the one that ended last, never a joint
   chamber), whether any seat is current, bills sponsored and cosponsored, the newest sponsorship
   day, the newest roll call voted in, and the later of the two. `python -m kestrel_ml.members`
   replaces every row in one transaction each hour, at 47 past, as `kestrel_ml`. The web role
   only reads it.
2. **Counts cover every session**, and count the same bills as `/bills?sponsor=<id>` and the member
   page: standing sponsorships (`removed_on` null) of bills the source still publishes. A
   sponsorship's day is its `added_on`, else the bill's introduction. Activity counts recorded roll
   calls only, not removed ones and not voice votes.
3. **Former members** are listed once, by their last seat, and only when no seat is current: a
   state legislator who went to Congress is listed by the Congress seat. "Both" lists sitting and
   former members together. The listing follows the table, so a seat that ended in the last hour
   moves to Former at the next refresh.
4. **Search.** Each word must match. A word of digits matches the district code exactly or the
   district number without leading zeros ("15" finds district 15, not 115). Other words match the
   name, the district name, or the name of a committee the member sits on now.
5. **Committee filter** shares the `committee` parameter with the makeup chart's highlight, so the
   list and the chart show the same members. The picker appears once a legislature is chosen, and
   names each committee's chamber. When the address names no chart chamber, the chart follows the
   committee's chamber. A committee from another legislature is dropped on read.
6. **Sort menu.** Six orders are too many for a segmented control (design spec section 4), so the
   sort is a menu beside the summary sentence, with links under `<noscript>`. Members with no row
   yet sort last.
7. **Bills column.** The sponsored count links to `/bills?sponsor=<id>`. The cosponsored count is
   plain text: the bill list has no cosponsor filter yet. The source line names the count and its
   time.

## Consequence

The sorts and the former filter cost one join on open. The counts and the former listing can be up
to an hour behind the bill and member data, and the source line says when they were counted. A
cosponsor filter on the bill list would let the cosponsored count link to its bills.
