# 0905. List organizations that are likely one, and merge none

- Date: 2026-12-24
- Task: K-1034. Builds on decisions 0324 and 0329 (matching), 0840, 0861 and 0875 (rollups and pages)

## Context

A load makes a new `core.orgs` row for a name close to an older one and queues the pair in `core.org_match_queue`. Nobody has reviewed that queue: 11,581 pairs were open on 2026-12-24, and most are different bodies. "Travis County municipal utility district no 11" and "no 12" score 0.92. A score is never proof.

## Decision

**Duplicate organizations stay separate on the site.** Each keeps its own page, reports, totals and follows. Nothing in Kestrel merges two organizations, and no organization in production is merged into another (checked 2026-12-24).

`python -m kestrel_ingest.lobbying.duplicates list --out pairs.csv` writes the pairs a strict rule finds, for a person to read. No crontab line runs it. It writes three files:

- `pairs.csv`: the pairs.
- `pairs-left-out.csv`: pairs the rule matched and a block or a missing shared place left out, with the reason.
- `pairs-totals-move.csv`: groups that would move a federal total if they were joined, with the figures.

It changes nothing. Every read runs in one transaction that is read only from its first statement, so Postgres refuses a write whatever login or database the command is given. The setting is on the transaction and not on the session, because a pooled connection outlives the command and would carry the setting to its next user. All reads see one snapshot.

### The rule

It compares normalized names of organizations merged into nothing. Two match only when the sole difference is one of:

1. **Small words:** and, of, the, for, in, and the company suffixes inc, llc, co, company, corp, corporation, ltd, anywhere. The other words are the same, in the same order.
2. **Initials added:** one name is the other plus one first or last word that is exactly that name's initials, without its small words, three letters or more.
3. **Spacing:** the names are equal without their spaces, and both have three words or more. "UC Health" and "UCHealth" are two health systems.

Whichever rule matched, a pair is blocked by a difference in its numbers (as whole numbers, in order, in the normalized name or the name as filed), in the number or letter after no, number, chapter, local or district, by a place in only one of the names, or by "on behalf of" in only one.

How the parts the rule leaves open are read, each to the strict side:

- **Places** are the states, their abbreviations, and every county and incorporated city in the Census Bureau's 2024 Gazetteer (public domain; the names alone are in `lobbying/us_places.txt`, 134 KB). A few are also ordinary words: Northwest is a city in North Carolina, so "North West Growers Union" and "Northwest Growers Union" are left out, and so are initials that spell a place ("ADA").
- **As filed.** Places are compared in the name as filed too, because the normalized name drops "PA" and "NV" as company endings, and notes such as "formerly ...". "Alder Growers of Peas, PA" and "Alder Growers Peas, NV" are two bodies.
- **"in" and "co"** are small words as well as Indiana and Colorado. Either counts as the state after a comma, a bracket or "of", as the first word, or in capitals anywhere ("& CO", "CO." after a space and "CO-OP" do not), and "in" also as the last word. A doubt blocks the pair.
- **Groups.** Names that match one another form a group only if every pair in it matches and every pair reports in one place. A group is listed whole or not at all.
- **A pair a reviewer already decided** in the queue is left out.

This round takes only pairs where both report lobbying in one place.

### What the list shows

Both names as filed, their PDC ids, the places both report in, each one's reports there and in all, and the rule. `company_ending_only` marks a pair that differs by a company ending alone (Inc, LLC, Corp, Co, Ltd, Company), since those can be two companies. They stand together, first.

It also says what joining a pair would mean, to help a later decision. `survivor_*` is the organization with the most reports over all places; on a tie, the older row. `shown_name` is the fuller name as filed: more words, then more letters, then not all capitals; if still equal, the survivor's own. A note that is no part of a name ("formerly ...", "contracted through ...") does not count.

### Why some groups would move a total

- **A state's** totals add up report rows and never read whose they are, so joining two organizations can move none.
- **The federal** spending total does read it: an organization that files for itself counts its own expenses, and any other counts its firms' income. Joining one of each lowers the total, and joining a firm with its client changes which reports are subcontracts. The listing works out each group's federal total before and after for every quarter, by the rollup's own rule, its nulls included: a report whose registrant has no organization counts for neither side. A test checks those figures against a real rollup, over every mix of an organization or none on each side, `self_select` true, false or null, and amounts, zeros and nulls.

## Not built: merging

An `apply` and an `undo` were written and removed before merge. An outside review found faults in both that need a redesign:

- A load that runs beside an apply can change an organization between the check and the merge.
- After an interrupted run, `undo` can reverse groups another run merged.
- `undo` leaves with the surviving organization what later loads filed under it by a merged name.
- When another rollup holds the lock, the totals are not rebuilt and the command still reports success.

Merging would also need changes to alerts, lookups and Connections, which were removed with it because they do nothing while no organization is merged. The task file says where the code is kept. Any merge needs a new decision.

## Consequence

- A reader can still meet one body under two names, each with a part of its reports.
- Pairs that share no place are in the left-out file only.
