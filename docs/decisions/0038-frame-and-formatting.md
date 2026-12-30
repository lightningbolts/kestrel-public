# 0038 Page frame, metadata, and formatting

## Context

A review of the live site found small faults on most pages. Dates were printed in four styles. Times named no zone, and Workers run in UTC. Percents had one decimal on one page and none on another. Middle dots and raw source keys appeared in the text ("As of not yet fetched, from Govinfo bill status"). Bill sponsors showed raw govinfo strings. Pages had no titles. The frame had no skip link, breadcrumb landmark, sign-out control, or color scheme switch. The design spec (sections 2, 4, 9, and 10) sets the look, but it does not set these rules.

## Decision

- **One formatting module.** `apps/web/lib/format.ts` is the only place that formats a date, time, percent, or count.
  - A date reads "Nov 3, 2026". A legislative `date` is printed as stored, with no zone shift (rule 7).
  - A time always names its zone, as in "Nov 3, 2026, 4:05 PM PST". The zone is the jurisdiction's (`core.jurisdictions.timezone`), and `America/Los_Angeles` is the default when no jurisdiction applies. Hearing times and a bill's source line use the bill's zone.
  - A percent is whole points ("87%"). A value that would round to 0% or 100% without being exactly that keeps one decimal ("99.6%"), so a near-unanimous vote never reads as unanimous.
  - A count uses en-US thousands separators. "N days ago" and other counts go through `plural`.
- **Source lines.** A source we have read says "As of <time>, from <source>." A source with no recorded read time says "From <source>, last read time not recorded." The adapter key `govinfo-billstatus` is named "govinfo".
- **Separators.** Lists in running text use commas, never " · ".
- **Pager summaries.** These read "Bills 101 to 150 of 312." The row number of the first row is carried in the query string (`n`, `billsN`) next to the keyset cursor. It only labels the pager, and a wrong value changes nothing but the label. The total is shown only where a count is cheap: plain lists, but not search results.
- **Sponsors.** When the ingest has not matched a sponsor to a person, the page parses the govinfo string ("Rep. McClain, Lisa C. [R-MI-9]") and prints the name with a party suffix. It links the name only on a unique match among current members: same family name, plus the same district for the House, or the same state and party for the Senate. An ambiguous name stays unlinked.
- **Titles and crawling.** The title template is "%s, Kestrel". The bill, person, vote, committee, dashboard, and figure pages build their titles from the same cached read the page uses. `sitemap.xml` lists the public sections and the Washington and US dashboards. Bill and person pages are not listed until the sitemap can be built from a precomputed table (rule 25). `robots.txt` disallows the workspace, the API, auth, invite, unsubscribe, sign-in, sign-up, and `/find` (an address lookup), as the bot page describes. `/icon.svg`, `/robots.txt`, and `/sitemap.xml` are public through `PUBLIC_FILES` in `lib/route.ts`, and a test checks that each one exists.
- **Error pages.** The root, the public group, and the workspace each have a not-found page and an error page, so each one keeps its own frame and points to its own home.
- **Color scheme.** The footer has a three-way switch: Match device, Light, Dark. The choice is kept in `localStorage` and applied by a small script in `<head>` before first paint. It is never sent in a cookie, so shared cache entries stay the same for every visitor (decision 0035).
- **Frame.** Navigation links carry `aria-current`. Breadcrumbs sit in `<nav aria-label="Breadcrumb">` with a linked root. Every page has a skip link to `#main`. The workspace has a "Public site" link, a sign-out button (a POST to `/auth/sign-out`), and the public footer. At 640px and below, the public nav is one row that scrolls sideways, and every table sits in a `.scroll-x` wrapper.
- **No legal routes yet.** Privacy and terms pages wait for counsel review of `docs/legal` (K-20). The drafts still have open `[LAWYER: ...]` notes.

## Consequence

- New code must format through `lib/format.ts`. A raw `toLocaleString` call, or a percent built by hand, is a review failure.
- If a jurisdiction outside the Pacific zone is added, its times follow `core.jurisdictions.timezone` with no code change. Panels that span jurisdictions still use the default zone.
- The sponsor fallback costs one query per bill page that has unmatched sponsors. It goes away for a bill once the ingest fills in `person_id`.
- A visitor who blocks storage gets a theme choice that lasts for one page only.
