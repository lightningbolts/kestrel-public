# 0300 Former members come from openstates/people retired files; unmatched casts say Not matched

## Context

The people import (decision 0053) reads `data/<state>/legislature` only, the members seated now. Votes from an earlier term name members who have since left. With no stored role for them on the vote date, the name matcher (decision 0267) cannot link their casts, and the casts have no person and no party. The web app read a missing party as Independent, so a 2024 West Virginia roll call showed dozens of independents. On production on 2026-11-28, 39,830 West Virginia casts, 128,051 Virginia casts and 202,064 California casts had no person. Among them, 37,108 (WV), 119,614 (VA) and 200,574 (CA) carry the surname of a former member that openstates/people lists as seated in that chamber on the vote date. That is an upper bound on what the matcher can link, because it still refuses an ambiguous name.

## Decision

- **Source.** Former members come from `data/<state>/retired/*.yml` in the openstates/people repository archive that the committees import already fetches (decision 0264). It is the same approved source, read once per run, and the archive is stored raw first (rule 3).
- **What is stored.** Each former member's ended roles, through the same `parse_person`, `upsert_person` and `replace_roles` the people import uses. A role with no end date is dropped and counted (`open_roles_dropped`), so the import never opens a seat. A file with no usable role adds no profile. Washington and `us` are skipped, as in the committees import.
- **Casts.** After a state's people, the import fills party on their linked casts with no party (`cast_parties`, decision 0273). It then links that state's casts with no person by name (`cast_names.link_cast_names`, decision 0267) in batches of 500 votes, each committed. It writes no events (rule 5).
- **Schedule.** Sundays at 09:43 UTC after `committees`, under the people lock. `job.sh retired-people-start` (the worker-job workflow) runs it on demand.
- **Display.** A cast with no party is "Not matched" in the party table and on the seat chart, drawn in neutral grey. Independent means a member whose party is Independent.

## Consequence

- Earlier terms get a roster, so their roll calls show parties without a hand-made fix to production.
- A cast the matcher still cannot link is shown as Not matched, not as an independent.
- Illinois is a separate case. Many of its unmatched House casts carry senators' names, so loading former members does not fix them; they need their own task.
