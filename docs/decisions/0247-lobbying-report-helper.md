# 0247 Lobbying report helper

Date: 2026-11-26

Task: K-63. Spec section 18 B2; design spec section 11 (Lobbying log).

## Context

The spec says a lobbyist logs contacts and expenses against bills and clients, and at period end the app fills the state's activity report fields: for Washington, the PDC L-2 bill numbers, subjects, and expense lines, as a CSV and a printable form. Kestrel never files for the user. The spec does not list the L-2's sections or its rules, and it does not say who can read the log, which period a report covers, or how a report treats small expenses.

The PDC's own pages (pdc.wa.gov, "Preparing the report", "Entertainment", "Personal expenses and compensation", and the lobbyist FAQ, read 2026-11-26) say:

- The L-2 is monthly, due by the 15th of the next month, filed online by the lobbyist. Amounts go on the month they were incurred or earned.
- Its sections are Compensation, Subcontractor payments, Personal expenses, Entertainment Expenses, Election expenses, Direct lobbying, Indirect/Grassroots Lobbying, and Lobbying activity.
- Entertainment of more than $100 per occasion is itemized (date, who attended and each one's share, a description with the place's name and city, the employer, and the total). $100 or less is one lump sum a month.
- Lobbying activity names the subject, the bill number (or the issue when there is none), the lawmaker, committee, or agency lobbied, and the employer.

The helper reads only the workspace's own entries, so it adds no data source (AGENTS.md rule 1).

## Decision

1. **One table, `app.lobby_activity`.** A row is one contact or expense, or both at once (a lunch on HB 1110 with Rep. Alvarez): the lobbyist (an `app.users` id: the L-2 is one lobbyist's report), the client (the L-2's employer), the day (`date`, rule 7), the member or office lobbied (free text), an optional bill, a subject, an optional expense section and amount in cents, a description or payee, and, for entertainment, the place and the attendees. Checks: an amount comes with an expense section and only with one; a row names a bill, a subject, or an expense; and a row with no client is allowed only under Personal expenses ("Own funds", the PDC's source of funds for expenses that cannot be put on one employer). The expense sections are a closed `text` set with a `CHECK` (rule 27).
2. **Who sees it.** Owners, admins, editors, and viewers read the log. Editors and up add and remove entries. Client guests read nothing, even their own client's rows: the log holds the firm's compensation and spending for every client. Row-level security enforces this, and the app code says it again (rules 15 and 16). Adding and removing need the Firm plan (spec section 11), checked in app code as for amendment drafts, so a workspace that leaves Firm still reads what it logged. Each addition and removal writes to `app.audit_log`. Entries are removed and added again rather than edited, so the audit trail stays simple.
3. **The period is a calendar month.** The page and the export take `?period=YYYY-MM` and a lobbyist, defaulting to this month in Washington time and to the signed-in member. The report shows its due date, the 15th of the next month.
4. **How rows are filled** (`apps/web/lib/lobbying/l2.ts`). Compensation and personal expenses are one total per employer a month. Entertainment over $100 (10,000 cents, strictly more) is itemized; the rest is one "Non-itemized entertainment ($100 or less per occasion)" line per employer. Subcontractor payments, election expenses, direct lobbying, and grassroots lobbying are itemized by date with the description as payee or recipient. Lobbying activity is one line per employer and bill (or subject, with no bill), listing every distinct subject and office lobbied that month. Sections come in the L-2's order, employers by name with Own funds last. The $100 threshold is a constant: WAC 390-20-150 lets the PDC adjust it, and a change is a one-line edit.
5. **Exports.** `/w/[ws]/lobbying/export` returns the rows as CSV (RFC 4180, CRLF) under the state's field names, one line per row, with a leading `=`, `+`, `-`, or `@` escaped so a spreadsheet does not run a cell as a formula. The printable form is the same page with a print stylesheet: the folder tree, the account bar, the footer, the log, and the entry form stay off paper.
6. **Washington only, for now.** The bill field resolves in any legislature the menu offers (Washington first), but the report format is the L-2. Other states' activity reports are later tasks.
7. **The user files.** The line "You file this report with the Public Disclosure Commission. Kestrel fills in the fields from your log; it never files for you." sits under the page heading and again under the report heading.

## Consequence

- The log stores the names of public officials a lobbyist met or entertained, because the L-2 requires them. These are workspace records the user enters, not testimony records, so rule 11 does not apply. The privacy policy's list of workspace data (`docs/legal/privacy-policy.md`, section 3) does not mention the lobbying log yet; that copy needs an update by the owner's usual writer before the feature is sold.
- Months with no entries show "nothing to fill in". The PDC pages do not say outright whether a no-activity month needs a filed report, so the page makes no claim about it.
- `app.lobby_activity.bill_id` references `core.bills` with no cascade, like `app.notes`. Bills are retired with `removed_at`, not deleted.
