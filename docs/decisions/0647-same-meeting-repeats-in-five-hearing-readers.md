# 0647 One meeting, one row: Georgia copies and New York Senate notices

## Context

On 2026-12-07 an audit found live `core.hearings` rows that share a jurisdiction, start, agenda URL and committee but have different source keys in five readers. Each source was checked against its adapter and the source itself:

- **Georgia** (`ga-legis`, 64 rows in 32 pairs). The API (`/api/meetings`) lists one meeting twice, under two Outlook calendar item ids, with the same chamber, start, subject, room and agenda; the copy adds the Vimeo link. Both ids are listed at once, so the reader stored both. True duplicates.
- **New York Senate** (`ny-nysenate`, 25 rows). Open Legislation posts a change to a meeting as an addendum on the same agenda: "The meeting of the Committee on Health previously scheduled for 12:00 noon ... will now occur at 11:45 am", a new room, "is postponed", or a note at the same time. The reader stored each addendum as a meeting, so the original kept its old time and, when postponed, still read as held. A full read of 2025 and 2026 finds 36 such notice rows (more than the audit's 25, because a time change gives the notice a different start). True duplicates.
- **Connecticut** (`ct-cga`, 10 rows). The full Appropriations committee and its subcommittees meet at the same hour on one bulletin: the subcommittee rows are work sessions on Zoom, the full committee is a public hearing in a Legislative Office Building room, and two subcommittees (Health, Human Services) can meet at once. The audit grouped them because a subcommittee is stored under its parent committee. Real meetings.
- **Wisconsin** (`wi-legis`, 9 rows). Every row names a different committee (Retirement Systems and Tax Exemptions on one bill pair; Government Efficiency, Elder Services and Environment at one hour). They grouped only because Wisconsin hearings carry no `committee_id` yet. Real meetings.
- **Minnesota** (`mn-legislature`, 2 rows). The Senate posted State and Local Government twice for February 6, 2025 (hearing 18989, added January 31, and 19008, an informational fraud hearing added February 5); it cancelled both. Real postings, both stored as cancelled.

## Decision

- **Georgia.** Rows with the same chamber, start, subject, room and agenda URL are one meeting, keyed by the smaller calendar item id, so the answer's order never moves the key. Every listed id still counts as present, so a row stored under a copy's id is never cancelled or alerted while the copy is listed.
- **New York Senate.** Within one committee's agenda, addenda are read in order. An addendum whose note begins "The meeting of the Committee on ... (previously|originally) scheduled" revises the latest meeting before it: its time and room move to the notice's, or its status becomes `cancelled` when the notice says postponed or cancelled. An addendum at the same set time as an earlier meeting adds its bills to that meeting. An off-the-floor addendum (listed at midnight, no notice) stays a meeting of its own, as do notices whose original meeting sits on another agenda. Every listed addendum key still counts as present, so a row stored under a notice's key is never cancelled or alerted.
- **Connecticut, Wisconsin, Minnesota.** No change; the rows are real meetings.
- The 32 Georgia copies and the 36 New York notice rows already in production are deleted only with the owner's approval. No event refers to any of them. The New York originals are corrected by re-running the Senate meetings backfill, which writes no events (rule 5).

## Consequence

One row per Georgia and New York Senate meeting, and a moved or postponed New York meeting shows its real time or `cancelled`. Two gaps stay open: Wisconsin hearings carry no committee link, and a New York notice whose original meeting is on the previous week's agenda is still stored beside that original.
