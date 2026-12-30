# 0409 Small site details from the second review, and guessed addresses

## Context

The second website review (2026-12-01) found small gaps in the search dialog, the error page, the
sign-in page, the workspace bill table, two small components, the health page and three page
titles, and two addresses readers guess that were 404s: `/bills/<state>` and `/w/<ws>/clients`.
K-337 fixes them. A few points needed a choice the spec does not make.

## Decision

1. **Search "See all".** The dialog links to every match on the people directory
   (`/people?q=`), as it already did for bills (`/bills?q=`), whenever a legislator matches.
2. **Error page.** Inside `/w/<ws>/...` the error page links to the workspace home as well as
   to Kestrel home. The slug comes from the address; the workspace page checks access as usual.
3. **Sponsors.** The workspace bill table links the prime sponsor's name to `/people/<id>` with
   `PersonName`, as other tables do. The row query reads the person id from the same lateral row
   it already reads the name from (`p.id`, so a name with no person row stays plain text); the
   plan does not change.
4. **Health lag.** Past 48 hours a target or lag reads in whole days with the shared count
   format ("145 days", "1,250 days"); under that it keeps seconds, minutes and hours. The em
   dash stays the marker for no value. The breadcrumb takes the heading's words, "Ingestion
   health". The footer link keeps its label "Data health" (not this task's file).
5. **MCP day.** The day prints in the date style (decision 0038), "Nov 27, 2026". The counts are
   kept per UTC day (`dayOf` in `lib/mcp/usage.ts`), so "(UTC)" stays: a UTC day is not a
   Pacific day, and dropping it would misstate the window by eight hours. Moving the counts to a
   Pacific day is a change to the counter, left for a follow-up.
6. **Titles.** "Kestrel for organizations" and "The Kestrel crawler" already name the brand, so
   they use `title.absolute` and skip the "%s, Kestrel" template. `/find`'s tab matches its
   heading, "Find your legislators".
7. **`/bills/<state>`.** A permanent redirect (308) to `/bills?state=<state>` for a known code:
   a state, D.C. or Puerto Rico (`isStateCode`), or `us` for Congress, in any case. Anything
   else is a 404 with no database read. Public, through `route.public`, like the list.
8. **`/w/<ws>/clients`.** A temporary redirect (307) to `/w/<ws>/settings#clients`, where the
   workspace lists its clients. Temporary, so a clients page of its own can take the address
   later without browsers holding a cached permanent redirect. It is not public: the gate asks
   for a session, and the settings page checks membership.
9. **Bell dialog.** On a phone, where the bell panel is a modal dialog, Tab and Shift-Tab wrap
   inside it with the side panel's `trapFocus` and `FOCUSABLE` (`lib/panel.ts`). The wide-screen
   popover is not modal and lets Tab leave.

## Consequence

`/committees` and `/votes/map` stay 404s for now; they are listed as follow-ups. The tests are
`apps/web/test/k337-site-details.test.tsx`; three older tests that pinned the old wording
("Data health" crumb, "Day 2026-11-27", "Alice · Nov 27, 2026") change with this task.
