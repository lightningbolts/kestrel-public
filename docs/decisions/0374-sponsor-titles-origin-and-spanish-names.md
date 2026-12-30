# 0374 Sponsor titles, the origin chamber for a primary sponsor, Spanish family names, and middle initials

- Date: 2026-11-30
- Task: K-299. Changes decisions 0306 (one legislator matcher) and 0332 (more printed name forms).

## Context

An audit of the newest session of every jurisdiction on 2026-11-30 found these shares of current person sponsors with no person: Puerto Rico 29.6%, West Virginia 10.3%, Maryland 7.9%, South Carolina 4.6%, and under 4.5% elsewhere. (The U.S. figure of 7.1% was only removed rows. Every unlinked Congress row still current had a linked copy.) In those three:

- **Puerto Rico** prints a member with the father's and the mother's family names ("Jeison Rosa Ramos", "Karen M. Román Rodríguez"). The Open States people import stores many members with the father's alone ("Jeison Rosa", "Karen Román"). No printed form fit.
- **Maryland** prints the chamber as a title ("Delegate Guzzone", "Senator Guzzone"). The title was dropped before matching, and Guy and Pam Guzzone sit one in each chamber, so neither linked.
- **West Virginia** prints a family name alone ("Smith", "Hamilton"), and several such names belong to a member of each chamber. Decision 0306 matches a sponsor with no chamber across every chamber, because a cosponsor can sit in the other one, so these fit two members and linked neither.

The same audit found wrong links made by the initial rule of decision 0332. A middle initial or a middle name's initial was taken as the first initial even when the first name was printed in full, and even when the member's family name was only part of the printed one:

- "Ensol Rodríguez Torres" was linked to Ramón Torres (56 rows): the R of Rodríguez as Ramón's initial.
- "Angel L. Bulerín Ramos" was linked to Lourdes Ramos (42 rows).
- "Sergio E. Estévez Vélez" was linked to Elizabeth Rosa Vélez (36 rows).
- "Middlesex District Attorney Marian Ryan" was linked to Danny Ryan (25 rows in four forms): the D of District.

The same rule linked six forms correctly: "Carlos J. Méndez Núñez" (Johnny), "Luis J. Hernández Ortiz" (Javy), "James W. Morefield" (Will), "Walter Gerard Runte Jr." (Gerry), and "Buxton, David G." (Gregg).

## Decision

- **A title names the chamber.** When the source gives no chamber, "Rep.", "Representative", "Del.", "Delegate" and the Assembly titles name the jurisdiction's lower chamber, and "Sen." and "Senator" the upper. The sponsor is then matched in that chamber only, as if the source had given it. A chamber the source gives wins over the title. A title is ignored where the jurisdiction has no one chamber of that kind (Nebraska's senators sit in a unicameral legislature).
- **A primary sponsor sits in the origin chamber.** When a primary sponsor's name fits members of two chambers and no chamber is known, the name is tried again among the members of the bill's origin chamber. A cosponsor is not: it can sit in the other chamber. The origin chamber never overrides a name that fits one member.
- **Spanish family names.** When no other form fits, a name whose printed family name has two or more words is tried against members whose family name is its leading words ("Rosa" for "Rosa Ramos"). Only a first name decides here: the exact first name, a printed middle name, or a name from the nickname table, never an initial. "Héctor G. González López" links none of three González members, and "Rafael Santos Ortiz" does not link Rafy Santos.
- **Middle initials and middle names.** When the first name is printed in full, the initial tier uses its own initial. A printed middle initial also counts, but only for a member whose family name is every printed family word ("Méndez Núñez" for "Carlos J. Méndez Núñez"). A printed middle name fits a member whose first name starts with its first three letters ("Gerard" for Gerry), not one that only shares its initial. When the first name is itself an initial ("Buxton, D. G.", "R. Torres"), every printed initial counts, as before.
- **The wrong links are undone.** Migration `k299_wrong_name_links` sets the four wrong forms above back to no person, in Puerto Rico and Massachusetts and only where they are linked to that wrong person (159 rows). It does the same for four Michigan Senate cast names that print several members' family names run together ("Outman Runestad Victory", 11 casts), linked by the same rule to Roger Victory, Sam Singh and Jonathan Lindsey, and clears the party and district those casts copied. The catch-up relink then links Ensol Rodríguez and Sergio Estévez by the new rules. No event is written (rule 5: no alert fires on a corrected link).

## Consequence

- In Puerto Rico about 1,700 of the 3,213 unlinked current sponsor rows fit a member by the Spanish rule. The rest are party caucuses ("Miembros PNP"), nicknames not in the table ("Pellé", "Joito", "Chino"), and members the people import has not stored (Vimarie Peña Dávila, Héctor González López).
- Maryland's "Delegate" and "Senator" forms link wherever one member of that chamber has the family name. Two Delegates Lewis still link nobody.
- West Virginia's primary sponsors link. Its cosponsors printed by family name alone still link nobody when both chambers have that name.
- South Carolina's "M.M. Smith" and "J.L. Johnson" forms, and bare "Cox", are left as they are. Two or more members share each family name and initial, so no rule here can tell them apart safely.
- Roll-call casts use the same matcher, so the same forms link there, and a cast name is held to the same initial rule.
- The Michigan cast names that run several members together are a parsing fault of that source, not a name form. They stay unlinked here; fixing the parse is separate work.
- Rows already stored link when their bill or vote is written again, or when the people import adds or changes a member in that chamber (decision 0306). The catch-up command (`python -m kestrel_ingest.pipeline.legislators <state>`) links the rest.
