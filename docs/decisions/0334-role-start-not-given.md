# 0334 A role whose start the source did not give

- Date: 2026-11-29
- Task: K-256. Changes decision 0087 (a current role with no start date).

## Context

The Open States people repository lists many roles with no start date. The people import started a current one at the start of the current term (`term_start`, decision 0087: 2025-01-01 now) and left out an ended one. The name matcher seats a member only from a role's start, so the member's casts from before 2025 matched nobody. Barbara Boyd has served in the Alabama House since 1994; her only stored role starts on 2025-01-01. On production on 2026-11-29, 309 current roles in 39 chambers start on 2025-01-01, and in the 1% sample about 190 unlinked casts (mostly AL and WA, some GA, HI, KY, SD, NJ) were cast by a member whose role starts after the vote. Alaska's Cathy Tilton and Mike Rauscher had no House role at all: the source lists it as ended with no start date, so the import left it out.

## Decision

- **`core.person_roles.start_known`** (boolean, default true; migration `k256_role_start_known`) is false when the import set the start date itself.
- **The people import** (`people/openstates.parse_person`, used by the current and the former members' imports) starts a current role with no start date at the term's start, and an ended role with no start date the day before its end, both with `start_known = false`. An ended role with no start is no longer left out. Its party is the party on its stored start, else on its end.
- **The name matcher** (`cast_names._MEMBERS`) seats a member on a role with `start_known = false` before its stored start too, back to the end of the member's earlier role in any chamber (and with no bound when there is none). Sponsors (`legislators._SESSION_SEATS`) use the same rule against the session.
- **Relinking.** A people import that adds or changes a role with `start_known = false` relinks that chamber's casts and sponsors from the beginning (`earliest` returns `date.min`), not from the stored start.

## Consequence

- Members whose start the source omitted link on their earlier votes. Boyd's House casts before 2025 link to her.
- The stored start of such a role is still Kestrel's guess. The web app shows "since" from `start_date`; a later change can hide it when `start_known` is false. This task does not change the web app.
- Not fixed here: roles the source ends too early. Sixty-nine roles in 30 states end on 2024-01-01, which looks like a placeholder in the source (MD, IL, AZ in the sample, about 135 casts).
- The import must run once after the migration for the flag to reach the stored roles: `people-all`, then `retired-people`.
