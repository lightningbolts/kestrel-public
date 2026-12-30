# 0338 Washington's former members from openstates/people

- Date: 2026-11-29
- Task: K-259

## Context

- The retired-people import (K-220, decision 0300) reused the committees import's skip list, `{"us", "wa"}`. The committees import skips Washington because the WSLWS roster writes Washington's committees and seats (decision 0264). That reason does not hold for former members: the roster loads only the bienniums it is run for (2025-26 on production), so a member who left before 2025 has no stored role.
- On production on 2026-11-29, 37,686 Washington casts had no person, all on Open States votes of 2023-24: 21,985 House and 15,700 Senate, printed by family name ("Chopp", "Senn", "Billig", "Wilson, L."). Of the 31 names, 25 have a file in `data/wa/retired/` (234 files) with a role in the right chamber on the vote date.
- The WSLWS roster made four profiles with no OCD id for members who have since left (Bill Ramos, Tana Senn, Joe Nguyen, Chris Kilduff), from the 2025-26 member lists. Ramos's profile holds 639 casts linked by WSLWS member id. Their seats are ended, so the people import's adoption (`adopt_same_seat`, decision 0053), which looks only at open roles, would not find them, and the import would make a second profile for each, splitting the member's votes and seating two "Ramos" in one district.

## Decision

1. **Washington is read like every other state.** `people/retired.py` has its own skip list, `{"us"}` (Congress comes from congress-legislators). `retired-people --state wa` loads Washington alone.
2. **A former member adopts the roster's profile.** Before it writes a former member, the import gives the OCD id to the one profile with no OCD or Bioguide id that has a role in one of the member's chambers and districts, with the same family name, whose span meets that role's span (`adopt_former`). The profile keeps its WSLWS member id, so the casts the roster linked by id and the earlier casts linked by name are on one profile. The member's roles from the file then replace the roster's role (it has no `source` tag, decision 0107), so Senn's House seat ends on 2025-01-22, as the source says, not when the roster last saw a roll call. When two profiles fit, none is adopted: a second profile is safer than joining two people. Counted as `people_adopted`.
3. **The WSLWS roster stays consistent.** On its next run it finds the member by member id, makes no new profile, and opens no new role, because the replaced role still covers the biennium's start. It no longer renames the profile, since it now has an OCD id (decision 0107).
4. **Source errors are kept as the source has them.** Several files list a member's earlier House years as a Senate role (Bill Ramos, Emily Alvarado, Drew Hansen), and two files (Chris and Christine Kilduff) describe one seat. The import stores roles as the source gives them (decision 0300); a wrong chamber makes the matcher refuse or miss a name, never link a wrong member, because a name links only when exactly one seated member fits.
5. It writes no events and no deliveries (rule 5).

## Consequence

- From the 2026-11-29 sample, about 33,000 of the 37,686 Washington casts link after `retired-people --state wa`: 13 House names (about 17,250 casts) and 13 Senate names (about 15,700). About 4,700 stay unlinked: Alvarado, Hansen, Slatter, Chapman and Hale in the House, whose 2023-24 House service openstates/people stores as a Senate role or not at all. Correcting those files upstream links them on the next run.
- Joe Nguyen's and Tana Senn's roster roles, which the roster ended on 2026-03-12, take the end dates the source gives.
