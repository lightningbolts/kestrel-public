# 0624 Appointments and floor sessions in the public lists

- Date: 2026-12-06
- Task: K-596

## Context

The December 6, 2026 UI/UX audit found that Washington gubernatorial appointments lead `/bills`,
`/bills?state=wa`, and `/votes`. Kestrel stores an appointment in `core.bills` because that is the
only record table it has, with `classification` containing `appointment`; its title is a person's
name in capitals and its last action is often "Deceased." or "Resigned." The same audit found
Congress floor sessions on `/hearings` and the home page's "Hearings you can speak at" list at
"12:00 AM EST", long agendas printed in full, and every agenda item tagged "Other". The design spec
(§2) says a list should show what a reader came for, and (§10) that a page says a real fact in plain
words rather than a placeholder. The spec did not say how these record kinds should be filtered, how
a floor session is marked, or how a source's date-only time is shown.

## Decision

1. **An appointment is a record, not a bill.** The marker is
   `core.bills.classification && array['appointment']`, which covers Washington's `SGA` numbers and
   every other legislature's appointment record. The default `/bills` list, its count line, and the
   default `/votes` list leave appointments out. Each list's Type control shows them: the existing
   `type=appointment` value on `/bills`, and `type=appointments` on `/votes`. The person page's
   three-row "Recent votes" snippet leaves them out too. A vote on an appointment may also be a
   nomination or a rules vote with no bill; only the appointment classification is filtered.
2. **A confirmation is not a passage.** An appointment vote has no stored passage result (its
   threshold is `other`), so the vote list shows `Confirmed` when its ayes exceed its nays and
   `Not confirmed` otherwise, in the same `--ok` / `--bad` words as Passed and Failed. It reads the
   named casts when they exist and the reported counts otherwise. A tie or no counts shows no result.
3. **A floor session is not a hearing you can speak at.** `core.hearings.kind` is `floor` for a
   floor session; `takesTestimony` returns false for it, so the home page's list and the testimony
   buttons leave it out. `/hearings` still lists floor sessions, because the record is useful, with
   one note over the page's first one: "Floor sessions are listed here, but the public cannot
   testify at them."
4. **A local midnight start means the source posted no time.** `core.hearings` stores a date-only
   value as local midnight and has no separate flag. `hearingTime` writes "Time not posted" for a
   local 00:00 start and the usual zoned time otherwise; the page's lede is left out when its first
   hearing has no posted time. A source that truly meets at midnight would read the same way.
5. **Long agendas fold.** An agenda longer than five bills shows its first five; a `<details>` line
   says "Show all N bills", N being the full count. An item whose kind is `other` (the default,
   unknown kind) carries no tag after its title.
6. **The votes list opens on the reader's legislature.** The address's `state` wins, then the
   district cookie the address lookup sets, then Congress (`us`) rather than Washington. The
   legislature select still changes it.
7. **Date filters are native date fields.** On `/bills`, `/hearings`, and `/executive-orders` the
   dates are `type="date"` fields, themed by `color-scheme` as design spec section 3 describes. This
   replaces the typed `YYYY-MM-DD` text of decision 0044, which followed an older section 4 that
   ruled out native pickers; the current spec no longer does. The query parameters keep their names
   and format. A date applies when the field holds a whole date and the reader pauses for half a
   second (a pick from the calendar does not blur the field), or when it loses focus. The second
   field of each range has a visually hidden label ("Last action to", "Dates to").

## Consequence

The busiest public lists open on bills a reader can act on, appointments stay one Type choice away,
and a confirmation reads as a confirmation. A floor session stays visible on the hearings page
without promising testimony the public cannot give. A count line still matches the rows beneath it:
the stored `ml.bill_counts` totals have the appointment records subtracted before they are shown.
`/votes` now makes one indexed appointment lookup per page and one per stored count; appointment
records are a small share of each legislature, so the cost stays below the existing list reads.
