# 0332 More printed name forms: delegates, ended House roles, two-word family names, middle names and nicknames

- Date: 2026-11-29
- Task: K-256. Changes decisions 0267 (cast names) and 0306 (one legislator matcher).

## Context

About 1.95 million stored roll-call casts had no person on 2026-11-29. In a 1% block sample of `core.votes`, many of them were printed in forms the shared matcher (`pipeline.legislators`) did not read, though exactly one seated member had that family name:

- The House Clerk prints territory delegates as "Plaskett (D-XX)". No member has the state "XX", so all six delegates stayed unlinked on every 2025 and 2026 House vote.
- A House role that has ended has no district (decision 0005), so the matcher saw no state for it. "Cherfilus-McCormick (D-FL)", "Gonzales, Tony (R-TX)", "Kiley (CA) (R-CA)", "Swalwell (D-CA)" and "Scott, David (D-GA)" matched nobody.
- A two-word family name printed as one of its words: "Perez (D-WA)" for Marie Gluesenkamp Perez, "Hernandez (D-XX)" for Pablo José Hernández Rivera, Texas "Fischer" for Trey Martinez Fischer, Utah "Rohner, J." for Judy Weeks Rohner, Oklahoma "Hader", Idaho "Haws", North Carolina "Helfrich".
- A middle name, middle initial or nickname the member goes by: Virginia "C. Todd Gilbert", "N. Baxter Ennis", "W. Chad Green"; South Carolina "Brittain, T. Case, Jr.", "Sanders, Richard Blake"; Utah "Buxton, D. G."; Alabama "William Brock Colvin", "Kerry (Bubba) Underwood"; Arizona 'Denise "Mitzi" Epstein'; Illinois 'Hernandez, Elizabeth "Lisa"'. Formal names for members stored by a nickname, or the reverse: Pennsylvania "Robert Merski" (Bob), "Anthony Williams" (Tony), "Christine Tartaglione" (Tina); Ohio "William P. DeMora" (Bill); Alabama "William M. Beasley" (Billy); Virginia "Robert D. Orrock, Sr." (Bobby); Maryland "Long, R." (Bob Long).

Decision 0267 said "Bill Ohm" for William Ohm is not linked. That rule is reversed here.

## Decision

- **"XX" is a territory.** A printed state of "XX" limits the members to those whose seat is in American Samoa, the District of Columbia, Guam, the Northern Marianas, Puerto Rico or the Virgin Islands. "Scott (R-XX)" still links nobody.
- **No stored state is a fallback.** When no member of the printed state fits, the matcher tries the members whose state is not stored (an ended House role), with the same party and district rules. A member of the printed state always wins.
- **A part of a two-word family name.** When no member's whole family name fits, the matcher tries the first or last word of a family name of two or more words. It is a fallback: an exact family name always wins.
- **Other first names.** A print's middle names and middle initials, its nickname in parentheses, and its nickname in quotes are also tried as first names, after the first name itself.
- **Nicknames.** A fixed table of common English nicknames (`legislators._NICKNAME_GROUPS`) groups names that are one name: Robert, Bob, Bobby; William, Bill, Billy, Will; Anthony, Tony; and so on. A printed first name or initial fits a member whose first name shares a group with it. The forms are tried in order: the exact first name, then a middle name or nickname, then a nickname from the table, then an initial. The first form any member fits decides, and only one member fitting is a link, so "Bob Jones" links neither Robert Jones nor Bobby Jones when both sit.

## Consequence

- In the 1% sample, about 550 unlinked state casts (VA, TX, MD, SC, AL, PA, UT, OK, OH, AZ, IL) now link, and all 277 unlinked casts on 2025 and 2026 U.S. House votes do.
- Bill sponsors use the same matcher, so the same forms link there too.
- Forms still not linked: Kentucky prints a maiden name first ("Funke Frommeyer", "Raque Adams"), Maryland "Lewis Young", Georgia "ISLAM PARKES", and Georgia and Texas print a family name that two members share.
- A nickname that is not in the table is not linked. A table entry is added when a stored cast shows the need.
