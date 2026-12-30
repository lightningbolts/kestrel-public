# 0317 Lobbying log: suggested activity, Log a contact, and carry-forward

Date: 2026-11-29

Task: K-241. Spec section 18 B2; design spec section 11 (Lobbying log); builds on decision 0247.

## Context

The owner asked for a lobbying log that fills itself in where it can. A lobbyist already records much of a month's work in Kestrel: they set positions, write notes on bills, and attend hearings on bills their clients care about. Logging the same work again by hand is where L-2 lines get missed. Some amounts also repeat every month: a retainer (compensation) and routine personal expenses. The spec says nothing about prefilling the log or copying entries between months.

The audit log would show every action, but only managers may read `app.audit_log` (decision 0247 and the row-level security policy), and the log belongs to every lobbyist. The page also put the entry form above the month's entries, so a lobbyist scrolled past the form to see what was already logged.

## Decision

1. **Suggested activity** (`suggestions` in `apps/web/lib/data/lobbying.ts`). For one lobbyist and month, the page lists:
   - each position the lobbyist set (`app.positions.set_by`, on the day of `set_at`);
   - each note the lobbyist wrote on a bill (`app.notes.author_id`, on the day of `created_at`; row-level security already hides another member's private notes);
   - each hearing, held by today, on a bill the workspace holds a stance on (any grade but monitor and neutral), with the committee or chamber as the contact. Cancelled and removed hearings are left out.

   Each day is the bill's legislature's own date (rule 7). A suggestion drops off once the log has an entry by that lobbyist for that bill on that day. The list is capped at 40 rows, newest first. Suggestions are never written to the log: each has an "Add to log" link that opens the form filled in, and the lobbyist checks and saves it. Note text never leaves the note; only the bill, day, client, and contact are filled.
2. **Log a contact.** The bill page (one link per position holder) and the dashboard's This week hearings show "Log a contact" to members who can log (an editor or above on the Firm plan). The link opens `/w/[ws]/lobbying` with `add=1` and the day, bill number, two-letter legislature code, client, contact, and subject in the query string, and the page opens Add an entry with those fields filled (`apps/web/lib/lobbying/prefill.ts`). Every field is checked on the way in, and anything malformed is dropped. The query string holds only public bill data and the workspace's own client id.
3. **Carry forward.** A button copies last month's Compensation and Personal expenses entries for the shown lobbyist into this month, on the same day of the month or the month's last day when it is shorter. An entry already in this month with the same client, section, amount, and description is not copied, so pressing it twice adds nothing. Each copy writes `lobby_activity.added` to the audit log with `carriedFrom`. Other sections (entertainment, subcontractors, election, direct, grassroots) are one-time spending and are not carried. The same Firm and editor checks as adding an entry apply.
4. **Page order.** Suggested activity, then the month's entries with their count and Carry forward, then the report, then Add an entry inside a closed `<details>` that a Log a contact link opens. The form shows the amount field only once an expense section is picked, and the place and attendees only for entertainment; before scripts run, every field shows.

## Consequence

- Suggestions are computed on page load from indexed workspace rows (positions and notes by workspace, hearing items by bill), so they stay within the request budget without a precomputed table (rule 25). If a workspace grows past that, the list can move into the insights job.
- National workspaces get suggestions and Log a contact from every legislature they track; only the report format stays Washington's L-2 (decision 0247, item 6).
- The labels "Suggested activity", "You set a position", "You wrote a note", "Hearing", "Add to log", "Log a contact", and "Carry forward from" are placeholders until the site's writer supplies the words.
