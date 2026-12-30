# 0337 Casts printed by the presiding officer's title

- Date: 2026-11-29
- Task: K-259

## Context

- Many chambers print the member in the chair by title, not by name: "Mr. President" and "Mr. Speaker" (Louisiana), "Speaker" and "Mr. President" (Maryland), "Mr. Speaker" (New York, Oklahoma, Mississippi, Idaho, Rhode Island), "Madam President" (Rhode Island), "MR PRESIDENT" (West Virginia), "SPEAKER" (Wisconsin), "Speaker(C)" and "Mr. Speaker(C)" (Texas), "President" (Colorado). No name matches such a cast (decision 0267), so it had no person. On production on 2026-11-29 there were 38,648 casts with no person printed as a bare "Speaker" or "President" title (LA 8,264, MD 7,385, NY 4,516, TX 3,576, RI 3,469, OK 3,313, MS 1,685, ID 936, WV 828 and fewer elsewhere). The K-256 investigation's figure of about 210,000 counted more than these titles; the query here matches only a bare title.
- **No stored table says who held the chair on a given day.** `core.person_roles.title` comes from openstates/people `extras.title`, which describes only the member's current term and gives no date the office began. Louisiana, Maryland, New York, Texas, Oklahoma, Rhode Island and Mississippi carry no presiding title at all, and Mississippi's current Speaker, Jason White, is stored as "Speaker Pro Tempore". The committee and leadership data of the Open States people import holds no officers. So the office cannot be read from stored data for a past vote.
- **The roll proves it when the roll is complete.** On production, of the title casts on rolls where every other cast is linked, those where exactly one seated member is on no other cast of the roll link to the officer the legislature names: Cameron Henry (Louisiana Senate, 2,478 casts), Bill Ferguson (Maryland Senate, 947), Carl Heastie (New York Assembly, 1,951), Joe Shekarchi (Rhode Island House, 580), Dominick Ruggerio then Val Lawson (Rhode Island Senate, 29 and 552, "Madam President" from 2025), Robin Vos (Wisconsin Assembly, 128), Mike Moyle (Idaho House, 100), Randy Smith (West Virginia Senate, 366), James Coleman (Colorado Senate, 23). On 488 Rhode Island House rolls from May 2026, Speaker Shekarchi is printed by name and Chris Blazejewski is the member not printed by name: the member in the chair that day. An office table would have named the wrong member there.

## Decision

1. **A title cast links to the one member the rest of a complete roll leaves out** (`pipeline/presiding.py`, called from `cast_names.link_cast_names` after the name matcher, so every path that links casts uses it: the vote writer, the people imports' relink, and the `legislators` catch-up). All of these must hold:
   - the title is the vote's one cast with no person after the name matcher, and it is a bare title (`is_title`: speaker, president, chair, presiding officer, with Mr., Madam, "the", "pro tem", or Texas "(C)");
   - the vote is a floor roll call of one chamber: no committee, not a joint vote, `record_kind = 'roll_call'`;
   - `counts_match` is true, so the title is one more vote and not a second copy of a member printed by name;
   - the vote has exactly as many casts as voting members seated in the chamber on the vote date (the matcher's seating rule, decision 0334), and no more members are seated than the chamber has seats when `core.chambers.seats` is set;
   - exactly one seated member is on no other cast of the vote.
2. **Nothing else is linked.** A roll with any other unlinked cast, a short roll, a roster with a member too many, or a roll whose counts do not add up is left with the title unlinked. It is linked by a later pass once the people imports store the member the other cast names.
3. **No office table is added.** A table of presiding officers would be a new source, with dates typed by hand. It is not needed for the rolls this rule can prove, and it would be wrong on a day a pro tempore presides.
4. It writes no events and no deliveries (rule 5): it sets person, party and district on existing casts through `commit.set_cast_people`.

## Consequence

- From a production sample on 2026-11-29, the catch-up links about 7,640 title casts today: Louisiana Senate 2,478, New York Assembly 1,951, Rhode Island 1,649, Maryland Senate 947, West Virginia Senate 366, Wisconsin Assembly 128, Idaho House 100, Colorado Senate 23. More link as other casts on the same rolls link, for example after K-256.
- **The gap.** About 31,000 title casts stay unlinked. Louisiana House (4,293), Maryland House (4,018), Texas House (3,576) and Oklahoma House (3,313) rolls each have another cast no stored member matches ("Dickerson" in Louisiana, "Bagnall" and "Long, R." in Maryland, "Hader" and "Waldron" in Oklahoma, "Absent" and "Present" in Texas). Mississippi House (1,565), part of the Louisiana Senate (1,485) and West Virginia Senate (462) rolls have every other cast linked, but more than one seated member is on no cast: the stored roster holds a member whose role should have ended. Fixing those rosters, or storing the members the other casts name, links them with no further change here. A dated table of presiding officers from each legislature's own records would cover the rest; it is a new source, so it needs the owner's approval first (AGENTS.md rule 1).
