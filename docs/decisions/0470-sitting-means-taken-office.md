# 0470 A member counts as sitting only once they have taken office

- Date: 2026-12-03
- Task: K-412.

## Context

After the November 2026 election the people imports store the new members' roles: a start date in January 2027 and no end date. The web app's "current role" queries tested only `end_date is null`, so a member-elect counted as sitting next to the incumbent they replace. On production on 2026-12-03 `/people?state=wa&chamber=lower` read "121 members of 98 seats" and the national total read 7,978, while `/dashboards/wa` (precomputed by `ml.national_legislatures()`, which tests the start date) read the true 98.

## Decision

- **One rule** in `apps/web/lib/data/roles.ts`: a role is held on a day when `start_date <= day` and (`end_date` is null or `end_date > day`). The end is exclusive because `core.person_roles` ranges are `[start, end)`: the ingest ends an old role on its successor's start, the exclusion constraint uses `[)`, and the Washington roster reads roles the same way. With `>=` a member whose party changed would hold two roles on the day of the change. A role with an end date still ahead (an incumbent whose term ends in January) is held until then.
- **Today is the jurisdiction's date** (AGENTS.md rule 7): `(now() at time zone core.jurisdictions.timezone)::date`, from the joined jurisdiction where a query has one and from the role's chamber where it does not. A query that already tests a vote's or bill's own date keeps it.
- **Committee seats** (`core.committee_members`) use the same rule; a seat with no start date has held since its session began, as before.
- **Used by** the directory (`legislatures`, the current list, the committee filter and search), `membersFor`, the person page's seat, committee seats on the person and committee pages, the chamber makeup and its source, the filter menus' sponsors, and the search results' current flag.
- **A person named in a list** (a bill's sponsors, a watchlist row's sponsor, a draft's offerers, a committee's members) joins one role through `listedRole`: the one held today, else the newest. So a member with a current and a next-term seat is listed once, and a member-elect who prefiles a bill still shows the party of the seat they will take.
- **A member-elect's page** shows their next seat, labelled "Takes office <date>." with the plain member title, in place of "In office since" or "Served from". The profile picks the seat held today, else the next one, else the last.

## Consequence

- The directory, the chamber makeup and the filter menus count 98 Washington representatives again, and members-elect appear on the people directory once they take office, on their start date in the state's own zone.
- Queries that only order a person's roles to pick one for a label (follows, follow alerts, a dashboard's members, the sponsor filter's name) still prefer a role with no end date, so a member-elect's label there can name their next seat early. They count nothing, so this task leaves them.
- No migration, no change to ingest or `ml`.
