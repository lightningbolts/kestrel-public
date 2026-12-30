# 0828: Layout and usability rules (K-927)

## Context

K-927 fixes layout problems on Hearings, the workspace folder toolbar, sign-in, Bills, Connections, Needs attention and the report viewer. Some fixes needed a rule the spec does not give.

## Decision

- Two hearing rows are one meeting only when committee, place and agenda match, their other shown details match, and their times differ by 5 minutes or less. Rows are merged for display only; no data is deleted.
- At the same start, rows that share an agenda file, or one committee and a room written two ways, are one meeting unless their committee, chamber, room or agenda differ. A listing that leaves out the room or the bills does not differ.
- On the first week of Hearings the previous button is a disabled "Earlier week". The Upcoming and Past switch is the way to past hearings.
- The Hearings filter column is 300px at 1121px and wider, so no pill label wraps.
- Find, Position, Owner and Review filter the Activity view in SQL, before paging. As in the Table view, a filtered list leaves out removed bills.
- The sign-in card uses the owner's words. This replaces K-601's "Why it says Click" note and session paragraph; no decision required them.
- /sign-in and /sign-up show no bell and no avatar. The account recovery state has its own Sign out button.
- Bill, hearing and floor vote filters start closed below 900px through one shared hook.

## Consequence

A hearing listed twice more than 5 minutes apart still shows twice. On a phone with scripts enabled whose script bundle fails to load, the filters stay closed.
