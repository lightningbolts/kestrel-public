# 0054 Room for more jurisdictions

## Context

The owner wants every state covered, and room to add more kinds of government later. `core.jurisdictions.kind` already allows `federal`, `state`, `territory`, `district`, `county`, and `city`. Production holds Congress, the 50 states, DC, and Puerto Rico (53 rows). The public site calls its member list "Legislators", which fits a legislature but not a city council or a county board.

## Decision

1. **The order of work.** First, every state has bills, votes, and legislators (K-03, decision 0053). Next come the island areas Open States does not cover (Guam, the U.S. Virgin Islands, American Samoa, and the Northern Mariana Islands), each only once a free source with no key exists. Counties and cities come last, and only on request from a paying workspace.
2. **Identity.** A new jurisdiction uses its OCD id (`ocd-jurisdiction/country:us/state:wa/county:king/government`) as `core.jurisdictions.id`. Chambers follow the pattern `<abbr>-council` or `<abbr>-board`. The `abbr` uniqueness index covers only federal, state, territory, and district rows, so county and city rows may share an abbreviation.
3. **Names.** Pages and routes say "people", not "legislators", so a council member and a state senator use one route (`/people`, with `/legislators` redirecting to it). Labels inside a state's pages may still say "Legislators" where only a legislature can appear.
4. **Sources.** Each new source still needs the owner's approval first (AGENTS.md rule 1). Local governments usually publish through Legistar, Granicus, or PrimeGov. Each would be an adapter with recorded fixtures (rule 14).

## Consequence

- Nothing in the schema changes now. A new kind of government needs its seed rows, an adapter, and a session model (councils seldom number bills by biennium).
- Rule 6 (bill identity) is written for legislatures. A council adapter needs its own identity rule in a later decision before it ships.
