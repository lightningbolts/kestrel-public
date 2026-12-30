# 0263 Seat totals are voting seats; delegates are shown apart

## Context

- The owner saw "439" on the People page's U.S. House chart. The House has 435 seats. Production on 2026-11-27 held 439 current `us-lower` roles: 433 voting members (2 seats vacant) and the six members without a floor vote, the delegates from D.C., Guam, the U.S. Virgin Islands, American Samoa, and the Northern Mariana Islands and Puerto Rico's resident commissioner (districts DC-AL, GU-AL, VI-AL, AS-AL, MP-AL, PR-AL).
- The seat chart's center showed the number of dots drawn, which was every sitting member. The "for a majority" line used `core.chambers.seats`, so it said 218 under 439. The dashboard's makeup panel counted delegates in each party's seats and in party control.
- The Maine House has the same shape: 151 voting seats and two tribal representatives without a vote (3 M.R.S. sec. 1 and 2). Decision 0110 kept their roles current and left showing them apart to the web app.
- `core.chambers.seats` already holds every state's voting seats from its constitution and statutes (decision 0110, `backfill.seed.SEATS`). Only Puerto Rico's two chambers have none: Article III, section 7 of its constitution adds minority seats after each election, so the size changes by term (53 representatives and 28 senators sit today against a base of 51 and 27). Joint chambers hold no members.
- `core.districts.seats` is 1 for every district in ten multi-member chambers (the Arizona, Idaho, Maryland, New Hampshire, New Jersey, North Dakota, South Dakota, and Vermont Houses and the Vermont and West Virginia Senates), so their district maps' seats do not add up to the chamber's. Washington's House has 2 per district, which is right. The D.C. Council's map holds its 8 wards; its 5 at-large seats have no district.

## Decision

1. **A seat total is the chamber's voting seats**, `core.chambers.seats`. A chart's center shows that number and "N for a majority" (half the seats, rounded down, plus one). Vacancies are the seats less the voting members sitting, drawn as empty dashed dots and counted in the legend, so seats = members + vacancies. The district map's seats are not the source of the total.
2. **Members without a floor vote are not seats.** `core.person_roles.voting` (migration `k174_voting_seats`, default true) is false for the U.S. House's delegates and resident commissioner and the Maine House's tribal representatives. The people importers set it through `backfill.roles.votes`, the one rule: a `us-lower` district whose code starts AS, DC, GU, MP, PR, or VI (2 U.S.C. 25a; 48 U.S.C. 891, 1711, 1731, 1751), and a `me-lower` district label naming a tribe, nation, or band. They are listed under the chart as "Delegates (non-voting)" with their party and district, and are never in the total, the majority line, party seats, or party control. Their districts stay on the district map.
3. **No stated total, no invented one.** A chamber with no stated seats (Puerto Rico's) shows "N" over "seats filled", draws no vacancies, and gives no majority line. Party control then counts against the seats filled, as before, and the panel says so.
4. **The makeup panel** stores party seats and "All members" from voting members only, plus a `delegates` measure (a new value of `ml.dashboard_figures.measure`) for the members apart. Its facts give per chamber `seats`, `filled`, `vacant`, `needed`, and `delegates`. Party seats on the national map read `measure = 'seats'`, so delegates never color a state.
5. **An audit.** `python -m kestrel_ingest.people.seat_audit` lists every chamber's stated seats, voting members sitting, vacancies, non-voting members, and district-map seats in a read-only transaction, and flags a chamber with no total, more voting members than seats, or a map whose seats (with the delegates' own districts) differ from the total.

## Consequence

- The migration marks the six House delegates and Maine's two tribal representatives already stored. Ended Congress roles have no district, so the next Congress people import rewrites the ended delegate roles once with `voting = false`; nothing else changes.
- The dashboard job must run once after the migration for the makeup panel's new facts. Until it does, the panel shows its old wording.
- `core.districts.seats` in the ten multi-member chambers above (and New Hampshire's floterial seats) needs its own fix in the district loader (`districts/tiger.py`), which only the normalizer may write. The seat chart does not depend on it; the district map shows a vacancy in a multi-member district only once it is fixed.
- A new non-voting seat elsewhere (a territory legislature's, or another state's tribal seat) needs a line in `backfill.roles.votes` and a test.
