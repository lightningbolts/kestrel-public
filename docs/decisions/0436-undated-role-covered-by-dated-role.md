# 0436 An undated old-district role no longer ends a member's current role

- Date: 2026-12-01
- Task: K-366
- Builds on: decisions 0005 (people import, ended roles keep no district), 0107 (the import
  replaces only its own roles), 0334 (a role with no start date)

## Context

Production on 2026-12-01 held 44 current `hi-lower` roles for 51 seats and 23 `hi-upper` roles
for 25. openstates/people (commit 6c96e494, 2026-11-26) lists all 76 Hawaii members.

Every one of the nine missing members (House districts 3, 7, 8, 17, 19, 21, 26; Senate 17 and
20) has the same shape in their file: the current role in the new district from 2022-11-08, and
a role in their pre-2022 district with no start date that ends on 2022-12-30. Chris Todd:

```
- start_date: 2022-11-08, type: lower, district: '3'
- start_date: 2017-01-05, end_date: 2022-11-07, type: lower, district: '3'
- end_date: 2022-12-30, type: lower, district: '2'
```

Decision 0334 gives an ended role with no start date a start of the day before its end
(2022-12-29). The clip in `merge_stretches` then saw the current role overlap that later stretch
in the same chamber and ended it on 2022-12-29. The member was stored with two ended roles and
no current one. Daniel Holt (`retired/`, District 28 to 2026-04-08) has the same shape, so the
retired import stored his District 28 role as ended on 2022-12-29, which is why production showed
no role for him from 2022-12 to his departure.

Nothing else in the Hawaii files was lost: no district label, party, title or id differed.
Rachele Lamosao is stored correctly: her current role is Senate District 19 from 2025-12-03 and
links its district; her House roles to 2025-12-03 are ended and keep `district_id` null by
decision 0005 (the maps they were served under are not loaded), the same as every ended role.

## Decision

1. **A role with no start date that overlaps a dated role is left out.** In `parse_person`, an
   ended role with no `start_date` whose last day (the day before its `end_date`) falls inside a
   dated role of the same type (chamber) in the same jurisdiction is not stored. The dated role
   is the source's own record of that time; the undated one only repeats the old district's
   label. It is counted as `roles_covered` in the run (both the legislature and the retired
   imports, which share the parser).
2. An undated role that no dated role covers is kept as decision 0334 says (Troy Hashimoto's
   House seats, Karl Rhoads's House seats beside his Senate ones, Larry Rowe in West Virginia).
3. Nothing else changes: the import still replaces only roles with `source` null (decision 0107),
   never touches `wa-wslws` roles, and writes no events.

## The other chambers short of their seats

Counted from the openstates/people files of 2026-11-26, as of 2026-11-30, with the old and the new
parser. "Source" is the number of files with a role in that chamber open on that day.

| Chamber | Production (members/seats) | Source | Verdict |
| --- | --- | --- | --- |
| hi-lower | 44/51 | 51 | import loss, fixed (7 members) |
| hi-upper | 23/25 | 25 | import loss, fixed (2 members) |
| fl-lower | 114/120 | 116 | import loss, fixed (Angie Nixon, Fiona McFarland); the other 4 seats are real vacancies |
| ia-lower | 97/100 | 99 | import loss, fixed (Jane Bloomingdale, Pat Grassley); 1 real vacancy |
| ar-upper | 33/35 | 33 | real vacancy (2) |
| la-lower | 103/105 | 103 | real vacancy (2) |
| ma-lower | 157/160 | 157 | real vacancy (3) |
| mo-lower | 155/163 | 155 | real vacancy (8) |
| ms-lower | 120/122 | 120 | real vacancy (2) |
| nh-lower | 382/400 | 382 | real vacancy (18) |
| nm-lower | 67/70 | 67 | real vacancy (3) |
| ok-lower | 99/101 | 99 | real vacancy (2) |
| tx-lower | 148/150 | 148 | real vacancy (2) |
| me-lower | 153/151 | 153 | not an import fault: 151 voting seats plus the two tribal representatives (Houlton Band of Maliseet Indians, Passamaquoddy Tribe), who sit without a floor vote (decision 0263) |
| us-lower | 439/435 | not read | not this import: congress-legislators loads it (decision 0005). 435 voting seats plus six delegates and the resident commissioner's seat (decision 0263) is 441, so 439 is two vacancies, not a role left open |

In every state the new parser gives each file with an open role a current role: no other
chamber loses a member. The same fix also restores Robin Scheu (Vermont House, Addison-1), and
gives nine other current members their earlier role's true end (Alaska 2, Arkansas, Maine,
Montana 2, Nebraska, New Hampshire, West Virginia: an earlier stretch had been clipped by the
undated one, and a one-day role in the old district is gone). In `retired/`, it changes 12 former members' ended roles (Hawaii 6, Florida 2,
Arizona, North Dakota, West Virginia 2).

## Consequence

- **Reload.** `python -m kestrel_ingest.backfill people --state hi` reloads one state;
  `people-all` reloads every state and runs daily at 09:13 UTC (`infra/cron/crontab`), and the
  `worker-job` workflow's `people-start` runs it now. `retired-people [--state hi]` reloads former
  members (Sundays at 09:43 UTC, or `retired-people-start`). None writes events (rule 5): they
  write `core.people`, `core.person_roles`, `core.person_other_names`, and fill casts' party and
  district. There is no dry-run flag: `--fetch-only` stores the payloads and stops without an
  import, and `--offline` then imports from the stored payloads.
- The next daily `people-all` after deploy fixes production with no other step. The first Hawaii
  run counts `roles_covered` 9 and `roles_replaced` 9 (more only if the source changed other
  files since 2026-11-26); the run after counts `roles_replaced` 0.
- K-355's Hawaii House roll-call check accepts votes again once the roster has 51 members.
