# 0306 One legislator matcher, linked at ingest time, with party and district from the role

- Date: 2026-11-28
- Task: K-225. Builds on decisions 0102 (sponsor matching), 0110 (party on linked casts), 0267 (cast names), 0273 (bounded fills) and 0300 (former members).

## Context

Rows that name a legislator were linked to `core.people` by three different rules. Casts used the K-172 name matcher. Sponsors used a SQL match on the full name, the family name, or "J. Wilson", so "Delegate Amprey", "Rep. Longmuir, Donald W.", "Sampson, William B., IV", "Jackson (11th)", "Levy B", "Burton, Jefferson S." and "Butler (M)" stayed unlinked. Committee and office sponsors ("COMMITTEE ON JUDICIARY", "GOVERNOR") were tried as people. Party and district on a cast were copied from the role by fill jobs, so a cast linked before its member's role was stored, or by a path that skipped the fill, showed no party. On production on 2026-11-28, US House vote 01a20158 had all 433 casts linked and every role stored, but no copies.

## Decision

- **One matcher.** `pipeline.legislators` holds the name parser and the matcher, and `cast_names` re-exports it. It reads titles before "Last, First" forms, suffixes after them, a district as an ordinal ("(11th)"), and a first initial in parentheses ("(M)") or after the family name ("Levy B"), and the Congress.gov party, state and seat in brackets ("[R-PA-1]"). A sponsor is matched among the members of its own chamber when the source gives one, else among every chamber's (a cosponsor can sit in the other chamber), members seated on the sponsor's date first, then those seated in the session. One fit links; two fit nobody. A person two names of one kind fit is linked to neither.
- **Bodies.** `core.bill_sponsors.entity` is `person`, `committee` or `office` (text with a check). A name with a committee word links to the committee of the same key in its jurisdiction (chamber and filler words dropped; the sponsor's chamber first, then joint, then any; active first; two left is no link). A name with an office word is classed `office`. Neither is ever matched to a person.
- **At ingest time.** Every writer links in the transaction that writes the rows. `_write_sponsors` (the normalizer and every fast adapter, through `commit_snapshot`) and `write_vote` (bill votes, `commit_bill_votes` for the House Clerk and the Senate, loose votes) already called the matchers; they now call the shared one. The people imports (Open States people, Congress legislators, WA roster, former members) collect the earliest role start of each member they add or change, then call `relink_chambers` for those chambers from that date, which links the stored unlinked casts and sponsors. No relink runs when nothing changed.
- **Party and district.** A trigger, `core.vote_casts_role`, fills `party_at_vote` and `district_at_vote` from the role covering the vote date (else the nearest role) whenever a cast is inserted or its person set, so no page depends on a fill job. `core.cast_roles` gives every cast with the stored copy, else its role on the vote date; `vote_party_majorities`, `vote_cast_flags`, `vote_split_districts` and the vote page read it. The role is a plain left join (the exclusion constraint on `person_roles` allows one role per person, chamber and date), so the planner keeps caching the party lookup per vote and party: the workspace vote page query on a 435-cast vote measured 211 to 249 ms against 137 to 190 ms on main, and the public query 22 ms.
- **Catch-up.** `python -m kestrel_ingest.pipeline.legislators [--dry-run] [all | <state> ... | us]` links and fills the rows already stored, 500 votes or bills a statement, each committed, and writes no events (rule 5). It is a one-off backfill, with no cron line: new rows are linked as they are written.

## Consequence

- Sponsors and casts in every state and Congress are linked by one rule, and a fix to the parser reaches both.
- A people import may now write sponsor and cast links. It writes no events, so alerts never fire on them.
- The trigger keeps copies filled for every writer, including ones added later. The read fallback covers rows stored before it until the catch-up fills them.
- `cast_parties` fill jobs still run; with the trigger they find little to do.
