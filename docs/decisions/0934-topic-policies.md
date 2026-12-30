# 0934 Compare a topic by what each state's law says

- Date: 2026-12-25
- Task: K-1070. Replaces point 5 of decision 0851 ("No position is ever stated") for topics with readings, and point 9's tile map.

## Context

The topic page counted bills. The owner asked for how each legislature handles a topic: for abortion, how restrictive each state is next to the others at a glance, and the small differences policy by policy. They also asked for the MapLibre map in place of the square tiles. A count of bills cannot answer that, and the rule against stating a position kept the page from trying.

## Decision

1. **A topic can have readings.** `lib/topics/readings/<topic>.ts` holds, for each policy, the possible answers from least to most restrictive, and one reading for each state: the answer, the state's own detail ("12 weeks"), the section, the words it rests on, and any court order that changes it. Abortion is the first, with three policies: when it is banned, the waiting period, and parents of minors.
2. **Every reading shows its source.** A section Kestrel holds is linked and quoted. A state's own page is linked and quoted when Kestrel does not hold the section. Otherwise the reading names the report that lists the law (the Congressional Research Service or KFF) with its date, or the court report.
3. **Not read is its own answer.** A state whose law was not read is drawn with a dashed outline, listed last, and never counted as having no rule. "None found" means that the state's abortion sections were read and hold no such rule.
4. **The law in force, not only the law printed.** A rule that a court has struck down or blocked is listed as that, with the ruling's date. Where sources disagree (Wyoming, Ohio, Maryland, Massachusetts), the reading says so.
5. **Shades are the map's neutral steps,** never the party or position colors. Darker is always more restrictive.
6. **Readings are written by an AI model and say so on the page.** They are committed, reviewed text, not generated when a page opens, so every reader sees the same answer and no model key is needed. `make check-topic-readings` checks each quote against its source again; it reads live pages, so it runs by hand.
7. **One map.** The policy map and the bill map are the dashboards' MapLibre map (`TopicStatesMap`). The tile grid is drawn only where the browser cannot draw the map.

## Consequence

- Readings go out of date. The page shows the day they were read. Rerun the check and look for new rulings before moving that date.
- The abortion readings leave 8 states unread on waiting periods and 9 on minors, because Kestrel does not hold those sections and no open source with their text was read.
- Exceptions to the bans, public funding, telehealth and shield laws are not compared yet.
- A new topic needs a readings file and a line in `lib/topics/policies.ts`.
