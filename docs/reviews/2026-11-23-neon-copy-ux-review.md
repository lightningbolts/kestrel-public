# Copy and UI/UX review by Gemini 4 Neon

Status: **suggestions only, nothing applied.** Generated 2026-11-23 with `agy --model gemini-4-neon-high --mode plan` (read-only). Neon was given `AGENTS.md`, `docs/spec/design-spec.md`, and every `.tsx` file under `apps/web/app` and `apps/web/components` (tests excluded). It reviewed them in five batches, so each part below has its own sections 1 to 4 and its own Top 10.

## How to use this

Mark each item you want: keep, change, or drop. Anything marked "requires design-spec change" means a spec edit plus a file in `docs/decisions/` before code (AGENTS.md section 2).

## Claude's spot-check of Neon's claims

Checked against the source:

| Claim | Result |
| --- | --- |
| Home and Civic promise 14 days of hearings, `/hearings` shows 7 | Confirmed (`(home)/page.tsx:33,82`, `hearings/page.tsx:51,75`) |
| `Former u.s. senator` lowercasing | Confirmed (`people/[id]/page.tsx:118`; same in `components/PanelViews.tsx`) |
| `1 bills` / `1 seats` plural bugs on district map and figures | Confirmed (`dashboards/districts/[map]/page.tsx:113,125`) |
| `/bills` table lacks the `scroll-x` wrapper | Confirmed (`bills/(index)/page.tsx:153`) |
| Home lists Washington under "Other legislatures" | Plausible: `jurisdictionsWithBills` is not filtered by `HOME_STATE` |
| Reports page shows "A list" for viewers and guests | Confirmed (`w/[ws]/reports/page.tsx:54,108`: list tree loads only when `canEdit`) |
| Unsubscribe page links to workspace settings, not alerts | Confirmed (`unsubscribe/[token]/page.tsx:41`) |
| Seat keys navigate with `window.location.assign` instead of the side panel | Confirmed (`components/SeatKeys.tsx:73`) |
| Vote margin "off by one" (`VotePanel.tsx:97-100`) | **Not a code bug.** The code follows the spec's own example (57 over a line of 50 "cleared it by 8", `design-spec.md:148`). Whether the spec should say 7 is your call. |
| "Send to my legislators", "Who is behind it" | These labels come from `design-spec.md:237`. Changing them is a spec change, as Neon noted. |

Not every line item was checked. Treat the rest as proposals to verify when applied.


---

# Part A: Public site (apps/web/app/(public), error page, health table)


### 1. Copy changes

### Public navigation (`apps/web/app/(public)/layout.tsx`)

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| `apps/web/app/(public)/layout.tsx:14` | `Legislators` | `All legislators` | Sits directly beside `Your legislators` (`layout.tsx:13`); distinguishes the full directory from the district lookup and matches the cross-link intent on `/reps`. |
| `apps/web/app/(public)/layout.tsx:39` | `Sign in` | `Sign in` (signed out) / `Workspace` (signed in) | Signed-in users who click "Public site" from a workspace have no visible nav link back to `/w`. |

### Public home (`apps/web/app/(public)/(home)/page.tsx`)

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| `apps/web/app/(public)/(home)/page.tsx:22` | *(missing `metadata` export)* | `export const metadata = { title: "Kestrel", description: "Track bills, recorded votes, hearings, and legislators in Washington and Congress." };` | Home sets no page description or explicit title. |
| `apps/web/app/(public)/(home)/page.tsx:53` | `Kestrel follows ${plural(billCount, "bill")} in this session, every recorded vote, and the members who cast them.` | Link `${plural(billCount, "bill")}` to `/bills?state=${HOME_STATE}` | Enforces the hard rule that every number links to the bills behind it. |
| `apps/web/app/(public)/(home)/page.tsx:82` | `All hearings in the next 14 days` | `All hearings this week` (or align `/hearings` and Home to the same 7-day window) | `/hearings` displays "Hearings in the next 7 days" (`hearings/page.tsx:75`), not 14 days. |
| `apps/web/app/(public)/(home)/page.tsx:179` | `Other legislatures` | `Legislatures` (or filter `HOME_STATE` out of `states`) | `jurisdictionsWithBills(client)` includes `HOME_STATE`, so Washington's home page lists "Washington" under "Other legislatures". |

### Public bills index (`apps/web/app/(public)/bills/(index)/page.tsx`)

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| `apps/web/app/(public)/bills/(index)/page.tsx:34` | `export const metadata = { title: "Bills" };` | Dynamic `generateMetadata` with legislature name + `description` | Browser tabs and search snippets show only "Bills" even when filtered to a specific legislature. |
| `apps/web/app/(public)/bills/(index)/page.tsx:128` | `Search by bill number, such as HB 1427, or by words in the title. Narrow the list by legislature, chamber, stage, subject, sponsor, or the date of the last action.` | `Search by bill number (such as HB 1427) or title words.` | Second sentence merely enumerates the filter controls directly below it (violates design spec §10 "Say it once"). |
| `apps/web/app/(public)/bills/(index)/page.tsx:142` | `No more bills. Back to the first page` | `No more bills. Back to the first page.` | Missing terminal period; inconsistent with other empty states. |
| `apps/web/app/(public)/bills/(index)/page.tsx:145` | `No bills match "${filters.q}". Check the bill number, or try fewer words.` | Append `<Link href={clearHref}>Clear filters</Link>.` when `clearHref` is non-null | Gives users an immediate recovery action when search + filters combine to zero results. |
| `apps/web/app/(public)/bills/(index)/page.tsx:147` | `No bills match these filters. Clear a filter or widen the dates to see more.` | `No bills match these filters. Clear filters or widen the date range.` (with `Clear filters` linked to `clearHref`) | `clearHref` is already computed on line 118 but unused in the empty state. |

### Public bill detail (`apps/web/app/(public)/bills/[state]/[session]/[id]/page.tsx`)

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| `apps/web/app/(public)/bills/[state]/[session]/[id]/page.tsx:100` | `No plain-language summary yet. The official title is above.` | `No plain-language summary is on file yet.` | Cuts spatial filler ("is above") per design spec §10 "Say it once". |
| `apps/web/app/(public)/bills/[state]/[session]/[id]/page.tsx:111` | `{stageLabel(bill.stage, bill.abbr)}.` | *(remove from paragraph)* | `<StageBar>` on line 108 already renders the stage label immediately above it ("Say it once"). |
| `apps/web/app/(public)/bills/[state]/[session]/[id]/page.tsx:112` | `The last action was on ${formatDate(lastAction.actedOn)}: ${lastAction.description}` | Ensure terminal period before `Next:` / `No hearing is scheduled.` | Action descriptions without trailing periods run straight into the next sentence. |
| `apps/web/app/(public)/bills/[state]/[session]/[id]/page.tsx:123` | `Type your address to see how your legislators voted` | `Enter your street address` | Restates the `<h2>How your legislators voted</h2>` heading directly above it ("Say it once"). |
| `apps/web/app/(public)/bills/[state]/[session]/[id]/page.tsx:126` | `None of your legislators has a recorded floor vote on this bill yet.` | Branch on jurisdiction match: if the saved district isn't in `bill.abbr` (and not `us`), say `Your saved legislators do not serve in ${bill.jurisdictionName}.` | Prevents misleading users whose saved WA district views a bill from another state. |
| `apps/web/app/(public)/bills/[state]/[session]/[id]/page.tsx:152` | `Not on this roll call` | `Different chamber` (when member's chamber ≠ vote's chamber) or `Not on roll call` | On a House vote, showing "Not on this roll call" under a user's State Senator implies they were absent. |
| `apps/web/app/(public)/bills/[state]/[session]/[id]/page.tsx:208` | `No votes on this bill yet.` | `No votes are recorded on this bill yet.` | Matches `No actions are recorded yet.` (`line 170`) and `No floor roll calls are recorded...` (`home:130`). |
| `apps/web/app/(public)/bills/[state]/[session]/[id]/page.tsx:227` | `Send to my legislators` | `Open official comment form` | The link opens an external legislative site rather than sending anything; the current label forces a defensive disclaimer on line 230. *(Requires updating design spec §9.)* |
| `apps/web/app/(public)/bills/[state]/[session]/[id]/page.tsx:230` | `Opens the Legislature's own comment form for {bill.identifier}. Kestrel does not send anything for you.` | `Opens the ${bill.jurisdictionName} Legislature's comment form for ${bill.identifier}.` | Once the button label is accurate, the disclaimer sentence is unnecessary. |
| `apps/web/app/(public)/bills/[state]/[session]/[id]/page.tsx:235` | `This bill is from the {key.session} session. The Legislature takes comments only on bills of the current session.` | `Comments are closed for the ${key.session} session.` | Shorter and avoids hardcoding "The Legislature" for Congress (`us`). |
| `apps/web/app/(public)/bills/[state]/[session]/[id]/page.tsx:238` | `We have no official comment form on file for {bill.jurisdictionName} yet.` | `No official comment form is on file for ${bill.jurisdictionName} yet.` | Neutral record voice matching `No sponsors are recorded.` (`line 270`). |
| `apps/web/app/(public)/bills/[state]/[session]/[id]/page.tsx:248` | ` The schedule changed.` | ` Schedule changed.` | Matches `hearings/page.tsx:116` (`Schedule changed`). |
| `apps/web/app/(public)/bills/[state]/[session]/[id]/page.tsx:260` | `We have no testimony sign-up link on file for this legislature yet.` | `No testimony sign-up link is on file for ${bill.jurisdictionName} yet.` | Consistent neutral voice and names the jurisdiction explicitly. |
| `apps/web/app/(public)/bills/[state]/[session]/[id]/page.tsx:268` | `Who is behind it` | `Sponsors` | Plainer, matches `Prime sponsor` (`line 276`) and avoids implying donors/lobbyists. *(Requires updating design spec §9.)* |

### Bot info (`apps/web/app/(public)/bot/page.tsx`)

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| `apps/web/app/(public)/bot/page.tsx:24` | `Every request starts with Kestrel/ and links to this page.` | `The User-Agent header starts with Kestrel/ and links to this page.` | Technically accurate (HTTP requests start with the method, not `Kestrel/`). |

### Civic tools (`apps/web/app/(public)/civic/page.tsx`)

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| `apps/web/app/(public)/civic/page.tsx:27` | `export const metadata = { title: "Civic tools" };` | Add `description: "Contact your legislators, sign up to testify, check voter registration, and see session cutoffs."` | Missing metadata description. |
| `apps/web/app/(public)/civic/page.tsx:57` | `We do not cover that legislature.` | `Kestrel does not cover that legislature yet.` + link to `/civic` | Avoids a dead end on an invalid `?state=` query. |
| `apps/web/app/(public)/civic/page.tsx:79` | `Type your address` | `Find your legislators` | Link text should state where it goes (design spec §2) and match the target page title. |
| `apps/web/app/(public)/civic/page.tsx:90-91` | `${publicHearings.length} ${publicHearings.length === 1 ? "public hearing is" : "public hearings are"} scheduled in the next 14 days.` `See the hearings` | Align query to 7 days (`days: 7`) and link the count itself: `<Link href={...}>${plural(publicHearings.length, "public hearing")}</Link> scheduled in the next 7 days.` | Fixes 14-day vs 7-day contradiction with `/hearings` and satisfies "Every number links to the records behind it". |
| `apps/web/app/(public)/civic/page.tsx:109` | `We have no testimony sign-up link on file for {state.name} yet.` | `No testimony sign-up link is on file for ${state.name} yet.` | Consistent neutral voice (compare `line 145`: `None on file...`). |
| `apps/web/app/(public)/civic/page.tsx:117` | `Each bill page links to the Legislature's own comment form for that bill.` | `Open any <Link href={`/bills?state=${state.abbr}`}>bill page</Link> to reach the official comment form.` | Turns a dead-end statement into a direct next step. |
| `apps/web/app/(public)/civic/page.tsx:119` | `We have no official comment form on file for {state.name} yet.` | `No official comment form is on file for ${state.name} yet.` | Consistent neutral voice. |
| `apps/web/app/(public)/civic/page.tsx:169` | `Deadlines{session ? `, ${session.name}` : ""}` | `Session cutoffs{session ? `, ${session.name}` : ""}` | Matches lobbyist vocabulary (`AGENTS.md` §9 Glossary) and the empty state on `line 171` ("cutoff dates"). |
| `apps/web/app/(public)/civic/page.tsx:171` | `The cutoff dates for this session are not entered yet.` | `No cutoff dates are recorded for this session yet.` | Matches standard record phrasing across the app. |

### Committee detail (`apps/web/app/(public)/committees/[id]/page.tsx`)

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| `apps/web/app/(public)/committees/[id]/page.tsx:20` | `return { title: data ? data.committee.name : "Committee not found" };` | Include chamber/jurisdiction and `description`, e.g. `${data.committee.name}, ${data.committee.chamberName ?? data.committee.jurisdictionName}` | Disambiguates same-named House/Senate committees (e.g., Ways & Means, Transportation) in tabs and search results. |
| `apps/web/app/(public)/committees/[id]/page.tsx:90-91` | `{makeup.seats.filter((s) => s.onCommittee).length} of {makeup.seats.length} members sit on this committee; the rest are faded, and the chair is ringed.` | Only append `, and the chair is ringed` when a chair is present in `makeup.seats` | Avoids stating a chair is ringed when no chair role is recorded. |
| `apps/web/app/(public)/committees/[id]/page.tsx:108` | `None in the next 14 days.` | `No hearings scheduled in the next 14 days.` + `<Link href="/hearings">All hearings</Link>` | Clearer empty state with a next step. |

### Dashboards index & scope (`apps/web/app/(public)/dashboards/(index)/page.tsx`, `[scope]/page.tsx`)

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| `apps/web/app/(public)/dashboards/(index)/page.tsx:20` | `Counts from the bills, members, and roll calls Kestrel stores. Every number links to the bills behind it.` | `Every number links to the bills or members behind it.` | Cuts redundant first sentence and fixes inaccuracy (seat figures link to members, not bills). |
| `apps/web/app/(public)/dashboards/(index)/page.tsx:39` | `No district maps have been drawn yet.` | `No district maps are loaded yet.` | "Drawn" reads like redistricting rather than data availability. |
| `apps/web/app/(public)/dashboards/(index)/page.tsx:55-56` | `A national map comes once Kestrel follows at least ten state legislatures live. Today it follows Washington and Congress.` | `The national map appears once ten state legislatures are live.` | Removes hardcoded "Washington and Congress" that will go stale as states launch. |
| `apps/web/app/(public)/dashboards/[scope]/page.tsx:47` | `No district maps have been drawn yet.` | `No district maps are loaded yet.` | Matches dashboards index. |

### District map (`apps/web/app/(public)/dashboards/districts/[map]/page.tsx`)

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| `apps/web/app/(public)/dashboards/districts/[map]/page.tsx:19` | `export const metadata = { title: "District map" };` | `generateMetadata` returning `{ title: m.name, description: ... }` | Every district map currently shares the generic title "District map". |
| `apps/web/app/(public)/dashboards/districts/[map]/page.tsx:57` | `{m.chamberId.startsWith("us-") ? "Congress" : m.abbr.toUpperCase()}` | Full jurisdiction name (e.g. `Washington`) | Consistent with `/dashboards/wa` title and `/bills/[state]/...` breadcrumbs. |
| `apps/web/app/(public)/dashboards/districts/[map]/page.tsx:68` | `District map` | `Districts by party` / `Bills sponsored by district` (matching active `color`) | Heading currently repeats the breadcrumb and page title ("Say it once"). |
| `apps/web/app/(public)/dashboards/districts/[map]/page.tsx:93-94` | `Fewer than twenty bills this session are sponsored by these members, so the map is not shaded. The table below lists them.` | `Fewer than 20 bills are sponsored this session, so the map is unshaded; see the table below.` | Tighter and uses numerals consistent with tabular data. |
| `apps/web/app/(public)/dashboards/districts/[map]/page.tsx:113` | `${s.bills.value} bills sponsored` | `${plural(s.bills.value, "bill")} sponsored` | Fixes `"1 bills sponsored"` grammar bug. |
| `apps/web/app/(public)/dashboards/districts/[map]/page.tsx:125` | `b.lo === b.hi ? `${b.lo} bills` : `${b.lo} to ${b.hi} bills`` | `b.lo === b.hi ? plural(b.lo, "bill") : `${b.lo} to ${b.hi} bills`` | Fixes `"1 bills"` grammar bug in legend. |

### Dashboard figure drill-down (`apps/web/app/(public)/dashboards/figures/[id]/page.tsx`)

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| `apps/web/app/(public)/dashboards/figures/[id]/page.tsx:23-29` | `seats: "seats"`, `introduced: "bills introduced"`, `passed: "bills passed"`, `bills: "bills"`, `sponsored: "bills sponsored"`, `unity: "average party unity, on roll calls on these bills"`, `unity_votes: "roll calls counted, on these bills"` | Pluralize nouns based on `f.value` (`1 seat`, `1 bill introduced`, etc.); change `unity` to `"average party unity across these bills"` and `unity_votes` to `"roll calls on these bills"` | Fixes `"1 seats"` / `"1 bills"` grammar bugs and removes awkward double "on ... on". |
| `apps/web/app/(public)/dashboards/figures/[id]/page.tsx:101` | `There is nothing behind this number: the count is zero.` | `No ${f.kind === "members" ? "members" : "bills"} match this count.` | Concise and direct. |

### Find your district (`apps/web/app/(public)/find/page.tsx`)

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| `apps/web/app/(public)/find/page.tsx:7` | `export const metadata = { title: "Find your district" };` | `{ title: "Find your legislators", description: "Enter your address to find your state legislators and members of Congress." }` | `<title>` ("Find your district") disagrees with `<h1>` and crumbs ("Find your legislators"). |
| `apps/web/app/(public)/find/page.tsx:21-24` | `The Census Bureau's geocoder, a free public service, turns your address into a point on the map and names the districts around it. Kestrel then checks that point against the official Census district maps stored in our own database, for the maps in effect today.` | `The U.S. Census Bureau geocoder converts your address into coordinates, and Kestrel matches that point against current official Census district boundaries stored in our database.` | Removes "map / district maps / maps" repetition and reads cleanly. |

### For organizations (`apps/web/app/(public)/for-organizations/page.tsx`)

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| `apps/web/app/(public)/for-organizations/page.tsx:11` | `Email and Slack alerts the moment a tracked bill moves, from one event per change.` | `Email and Slack alerts when a tracked bill moves, with no duplicate alerts.` | Replaces internal data-model jargon ("from one event per change") with lobbyist benefit. |
| `apps/web/app/(public)/for-organizations/page.tsx:12` | `Where your bills stand by stage, committee, and deadline, from tables we compute ahead of time.` | `Where your bills stand by stage, committee, and session cutoff.` | Cuts internal caching jargon ("tables we compute ahead of time") and uses "cutoff". |
| `apps/web/app/(public)/for-organizations/page.tsx:14` | `Scheduled reports for each client, built on our servers and sent as PDF or Word.` | `Scheduled client reports delivered as PDF or Word.` | Cuts architecture jargon ("built on our servers"). |
| `apps/web/app/(public)/for-organizations/page.tsx:36` | `Clients and client guest access, client reports, amendment drafting, passage odds and timing, vote predictions, and the audit log.` | Mark `passage odds and timing, vote predictions` as `(coming after the pilot)` or remove from 2027 pilot tier | `AGENTS.md:32` and `people/[id]:199` state ML is deferred until after the pilot; listing it unqualified on a 2027 pilot plan overpromises. |
| `apps/web/app/(public)/for-organizations/page.tsx:77` | `Sign in to create a workspace.` | `<Link href="/sign-up" className="btn primary">Create an account</Link> or <Link href="/sign-in">sign in</Link> to start a workspace.` | New visitors don't have an account yet; leading with "Sign in" is a friction point. |

### Hearings (`apps/web/app/(public)/hearings/page.tsx`)

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| `apps/web/app/(public)/hearings/page.tsx:25` | `export const metadata = { title: "Hearings" };` | Add `description: "Upcoming legislative committee hearings, agendas, and testimony sign-up links."` | Missing metadata description. |
| `apps/web/app/(public)/hearings/page.tsx:59` | `We do not cover that legislature.` | `Kestrel does not cover that legislature yet.` + link to `/hearings` | Avoids a dead end. |
| `apps/web/app/(public)/hearings/page.tsx:89` | `We have no testimony sign-up link on file for {data.state.name} yet.` | `No testimony sign-up link is on file for ${data.state.name} yet.` | Consistent neutral voice. |
| `apps/web/app/(public)/hearings/page.tsx:103` | `<th role="columnheader" />` | `<th role="columnheader"><span className="sr-only">Testify</span></th>` | Empty column header fails screen-reader accessibility; matches `bills/(index):162`. |

### Legislators directory (`apps/web/app/(public)/legislators/page.tsx`)

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| `apps/web/app/(public)/legislators/page.tsx:177` | `Independents and others` | `Independents` (or `Independent / other`) | Matches design spec §6 ("Democrats, independents, Republicans") and avoids wrapping/overflow in the segmented control at 640 px. |
| `apps/web/app/(public)/legislators/page.tsx:202` | `Clear the filters` | `Clear filters` | Shorter and matches standard action phrasing. |
| `apps/web/app/(public)/legislators/page.tsx:309` | `Showing {legName}. To see another legislature, pick it in the filters below.` | *(delete once Legislature selector moves above the chart)* | Only exists to apologize for placing the legislature picker below the chart it controls. |

### Legislator profile (`apps/web/app/(public)/people/[id]/page.tsx`)

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| `apps/web/app/(public)/people/[id]/page.tsx:118` | `Former ${role.toLowerCase()}` | Preserve `U.S.` casing (e.g. `role.replace(/^(?!U\.S\.)/, ...)` or explicit map -> `Former U.S. Senator`) | Currently renders `"Former u.s. senator"` and `"Former u.s. representative"`. |
| `apps/web/app/(public)/people/[id]/page.tsx:126` | `Served from ${formatDate(m.since)}.` | `First took office ${formatDate(m.since)}.` (or include end date when stored) | "Served from [date]." reads like a sentence cut off before "to [date]". |
| `apps/web/app/(public)/people/[id]/page.tsx:155` | `Following, alert off` / `Following. Alert me: ${alertSummary(a)}` | `Alerts: off` / `Alerts: ${alertSummary(a)}` | Fixes comma/period inconsistency and avoids repeating "Following" right under `<FollowButton>`. |
| `apps/web/app/(public)/people/[id]/page.tsx:192` | `Ideal point in this chamber` | `Ideology score in this chamber` (or `Voting alignment`) | "Ideal point" is academic political-science jargon unfamiliar to lobbyists and residents. |
| `apps/web/app/(public)/people/[id]/page.tsx:199` | `Scores are not computed yet. They come from the vote model, which runs after the pilot.` | `Voting scores are not available for this session yet.` (or hide/demote section while uncomputed) | Removes internal roadmap jargon ("vote model", "pilot") from public civic profiles. |
| `apps/web/app/(public)/people/[id]/page.tsx:212` | `No bills sponsored as prime sponsor in our records.` | `No bills are recorded as prime sponsor.` | Cuts "in our records" and matches `No committee seats recorded.` (`line 269`). |

### Your legislators (`apps/web/app/(public)/reps/(index)/page.tsx`)

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| `apps/web/app/(public)/reps/(index)/page.tsx:21` | `export const metadata = { title: "Your legislators" };` | Add `description: "Your state legislators and members of Congress, their committees, contact details, and recent floor votes."` | Missing metadata description. |
| `apps/web/app/(public)/reps/(index)/page.tsx:82` | `eyebrow="Your legislators"` | *(omit eyebrow, or show state name)* | Duplicates `crumbs="Kestrel / Your legislators"` directly above it ("Say it once"). |
| `apps/web/app/(public)/reps/(index)/page.tsx:93` | `Every legislator` | `All legislators` (styled as `.btn`) | Matches proposed nav label and fixes baseline alignment next to the `Use a different address` button. |
| `apps/web/app/(public)/reps/(index)/page.tsx:108` | `We have no current members on file for these state districts yet.` | `No sitting state legislators are recorded for these districts yet.` | Consistent neutral voice and uses `sitting` matching `/legislators`. |
| `apps/web/app/(public)/reps/(index)/page.tsx:143` | `We have no current members of Congress on file for these districts yet.` | `No sitting members of Congress are recorded for these districts yet.` | Same consistency fix. |
| `apps/web/app/(public)/reps/(index)/page.tsx:162` | `How your members of Congress voted` | `How they voted in Congress this session` (and line 127: `How they voted in the legislature this session`) | Makes the state and federal vote-grid headings parallel. |

### Ingestion health (`apps/web/app/health/HealthTable.tsx`)

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| `apps/web/app/health/HealthTable.tsx:39` | `As of {report.asOf ? when(report.asOf) : "never: the health check has not run yet"}.` | `{report.asOf ? `As of ${when(report.asOf)}.` : "The health check has not run yet."}` | Avoids the awkward phrasing "As of never: ...". |

---

### 2. Flow and wording consistency

1. **Duplicate address-lookup routes and mismatched labels (`/reps` vs `/find`)**
   - **Where:** `apps/web/app/(public)/layout.tsx:13` (`Your legislators` -> `/reps`), `apps/web/app/(public)/civic/page.tsx:79` (`Type your address` -> `/find`), `apps/web/app/(public)/find/page.tsx:7,13-14` (`Find your district` vs `Find your legislators`), `apps/web/app/(public)/reps/(index)/page.tsx:50-62`.
   - **Problem:** When no district cookie is set, `/reps` and `/find` are near-duplicate pages with different surrounding copy: `/find` explains privacy ("We do not store or log your address") but omits the `/legislators` fallback; `/reps` includes the `/legislators` fallback but omits the privacy note.
   - **Fix:** Make `/reps` the canonical empty-state experience (containing `<AddressForm />`, the concise privacy explanation, and the link to `/legislators`), point `/civic:79` to `/reps`, and either redirect `/find` to `/reps` or render the exact same shared body component.

2. **14-day vs 7-day hearing window mismatch**
   - **Where:** `apps/web/app/(public)/(home)/page.tsx:33,82`, `apps/web/app/(public)/civic/page.tsx:51,90-91`, `apps/web/app/(public)/hearings/page.tsx:51,75`.
   - **Problem:** Home and Civic query 14 days of hearings and promise "All hearings in the next 14 days" / "N public hearings in the next 14 days", then link to `/hearings`, which only shows 7 days ("Hearings in the next 7 days"). A user seeing a hearing 10 days out on Home clicks through and cannot find it on page 1 of `/hearings`.
   - **Fix:** Standardize Home and Civic to 7 days (matching design spec §4: Hearings = 7 days per page), or pass a clear week link.

3. **Broken public <-> workspace loop and new-user sign-up friction**
   - **Where:** `apps/web/app/(public)/layout.tsx:38-40`, `apps/web/app/(public)/for-organizations/page.tsx:76-78`.
   - **Problem:** (a) A signed-in user visiting any public page sees only `Sign in` in the header—no link back to their workspace. (b) A prospective firm/advocacy user finishing `/for-organizations` sees only `Sign in to create a workspace` pointing to `/sign-in`, with no `Create an account` (`/sign-up`) path.
   - **Fix:** On `/for-organizations`, make `Create an account` (`/sign-up`) the primary CTA with `Sign in` secondary. In `PublicLayout`, show `Workspace` (`/w`) instead of `Sign in` when the user has a session (if `PublicLayout` must stay static/cached, swap via a lightweight client check or keep `/sign-in` auto-redirecting signed-in users while showing a workspace link).

4. **Plain-text vs linked breadcrumbs and inconsistent hierarchy**
   - **Where:** Plain strings on `bills/(index):126`, `bot:14`, `civic:68`, `dashboards/(index):18`, `find:13`, `for-organizations:42`, `hearings:73`, `reps/(index):53,81` vs clickable `<Link>` chains on `bills/[state]/[session]/[id]:81`, `committees/[id]:32`, `dashboards/[scope]:27`, `dashboards/districts/[map]:57`, `dashboards/figures/[id]:83`, `legislators:99`, `people/[id]:108`, `votes/[id]:89`.
   - **Problem:** Users can click `Kestrel` in breadcrumbs on detail pages, but not on index pages. Separately, `votes/[id]:89` renders `Kestrel / Votes / {session} / {bill}` where `Votes` is unlinked (no `/votes` route exists) and `districts/[map]:57` shows `WA` instead of `Washington`.
   - **Fix:** Change `PageShell` / `Crumbs` to take typed `{ label: string; href?: string }[]` items so `Kestrel` and every valid ancestor route are always clickable links, and unify `votes/[id]` to `Kestrel / {Jurisdiction} / {Bill} / Vote`.

5. **Inconsistent terminology for the same concepts**
   - **Legislators directory:** `Legislators` (`layout.tsx:14`), `Every legislator` (`reps/(index):93`), `every sitting legislator and member of Congress` (`reps/(index):59`) -> standardize on `All legislators`.
   - **Session deadlines:** `Deadlines` (`civic:169,178`), `cutoff dates` (`civic:171`), `deadline` (`for-organizations:12`) -> standardize on `Session cutoffs` / `Cutoff` (matches `AGENTS.md` §9).
   - **Schedule updates:** `The schedule changed.` (`bills/[id]:248`) vs `Schedule changed` (`hearings:116`) -> standardize on `Schedule changed`.
   - **Missing-data voice:** `"We have no ... on file"` (`bills/[id]:238,260`, `civic:109,119`, `hearings:89`, `reps:108,143`) vs `"None on file"` (`civic:145`) vs `"No ... are recorded"` (`bills/[id]:170,270`, `committees/[id]:55`) -> standardize on neutral record phrasing (`No <item> is on file/recorded yet.`).

6. **Dead ends and missing cross-links**
   - **Invalid `?state=` parameter** (`civic:57`, `hearings:59`): prints `"We do not cover that legislature."` with no link back to covered states. Add links to available jurisdictions.
   - **Truncated cosponsors** (`bills/[state]/[session]/[id]:279`): prints `and N more cosponsors` as dead text with no way to reveal them. Wrap the remainder in a `<details><summary>Show N more cosponsors</summary>...</details>` disclosure.
   - **Silent truncation on Home** (`(home)/page.tsx:98,125`): slices hearings to 8 and votes to 6 with no count of remaining items and no link to more votes. Add `"Showing 8 of N"` when truncated and add a link to `/bills` or a `/votes` archive (also needed for the `G then V` shortcut in design spec §10).
   - **Committees -> Bills** (`committees/[id]/page.tsx`): shows members and 14-day hearings, but no link to bills referred to or heard by that committee.
   - **Vote -> Bill** (`votes/[id]/page.tsx:86-109`): the only link back to the bill is inside the breadcrumb. Put a `View {billIdentifier}` button in `PageShell`'s `actions` slot.
   - **Dashboards -> Bills/Legislators/Hearings** (`dashboards/[scope]/page.tsx`): add quick links in the head actions to that legislature's bills, legislators, and hearings.

---

### 3. UI/UX proposals

Ranked by impact.

### 1. Add bill text, versions, and fiscal notes to the public bill page
- **Problem:** `apps/web/app/(public)/bills/[state]/[session]/[id]/page.tsx` renders summary, stage, your legislators' votes, history, and roll calls, but omits bill text and versions completely. Design spec §1 & §9 explicitly require `bill text` on the bill page (and lobbyists/lawyers need to distinguish original, substitute `SHB`/`SSB`, and engrossed `ESSB` versions).
- **Proposal:** Add a **Bill text** section (or tabbed text/version switcher with links to official PDF/HTML text and fiscal notes if full text isn't stored yet) below History, listing every version (`Original`, `Substitute`, `Engrossed Substitute`) with its date and word-diff or text view.
- **Expected effect:** Turns the bill page from a status stub into the primary research page lobbyists and policy staff actually work from.

### 2. Move the Legislature selector above "Makeup of the legislature" on `/legislators`, and add a Legislature switcher to `/civic`
- **Problem:** On `apps/web/app/(public)/legislators/page.tsx:111-150`, the chamber seat chart (`<Makeup>`) renders *above* the `Legislature` dropdown that controls which legislature it shows, forcing an explanatory apology on line 309 (`"Showing Washington. To see another legislature, pick it in the filters below."`). On `apps/web/app/(public)/civic/page.tsx`, `?state=` is supported in code (`line 42`) but has no UI selector at all. Meanwhile `apps/web/app/(public)/hearings/page.tsx:78-88` uses a plain comma-separated text line instead of `<Segmented>` / `<MenuSelect>`.
- **Proposal:** Place a consistent legislature switcher (`<Segmented>` for ≤5 jurisdictions, `<MenuSelect>` for more) at the top of `/legislators`, `/hearings`, and `/civic` directly under the page head so every control sits above the content it filters.
- **Expected effect:** Eliminates inverted hierarchy, removes apologetic helper copy, and makes multi-state navigation uniform across all public index pages.

### 3. Enforce `PageShell` and responsive table wrappers across every route
- **Problem:** Four pages bypass `PageShell` and hand-roll `<main>` + `<Crumbs>` + `<div className="head">` (`apps/web/app/(public)/dashboards/[scope]/page.tsx:25-36`, `apps/web/app/(public)/dashboards/districts/[map]/page.tsx:55-65`, `apps/web/app/(public)/people/[id]/page.tsx:106-169`, `apps/web/app/health/HealthTable.tsx:36-42`), violating design spec §4. Worse, `apps/web/app/(public)/bills/(index)/page.tsx:153` wraps its 5-column bill table in `<div className="box">` **without `scroll-x`**, and `HealthTable.tsx:47-48` omits `.box` and `.t`.
- **Proposal:** Add `scroll-x` (or responsive `stack` styling matching `/legislators:206`) to the `/bills` table; adopt `PageShell` on `/dashboards/[scope]`, `/dashboards/districts/[map]`, `/people/[id]` (extending `PageShell` with an optional leading media slot for the legislator photo), and `/health`.
- **Expected effect:** Prevents horizontal layout breakage on 640 px screens and guarantees uniform page width, padding, and header rhythm across the entire site.

### 4. Make `/hearings` filterable and actionable for lobbyists, and add testimony links on Home & Committee pages
- **Problem:** `apps/web/app/(public)/hearings/page.tsx` lists every committee across 7 days with no way to filter by chamber, committee, or agenda kind (`Public hearing` vs `Committee vote` / executive action), and `nextHref` (`line 166`) lets users paginate infinitely into empty future weeks. On `apps/web/app/(public)/(home)/page.tsx:80-120`, the section titled `"Hearings you can speak at"` omits the `Sign up to testify` link; `apps/web/app/(public)/committees/[id]/page.tsx:106-130` likewise omits testimony links and hearing locations. Additionally, `hearings/page.tsx:134` prints `{i.title} {KIND_WORDS[i.kind]}` with only a space separating them.
- **Proposal:** Add chamber, committee, and agenda-kind filters (`All`, `Public hearing`, `Committee vote`, `Work session`) to `/hearings`; separate item title and kind cleanly (comma or muted sub-line); add a compact `Testify` link on Home and Committee hearing rows where `signup` exists; and show a hearing count in the pager summary while capping forward pagination (or indicating `"No further hearings scheduled"`). *(Filters on `/hearings` are an enhancement beyond design spec §9's minimal table—flag for spec update.)*
- **Expected effect:** Cuts time-to-find for lobbyists checking executive-session calendars or preparing sign-in testimony during busy committee weeks.

### 5. Fix District Map scroll jumps, add side-panel interaction, and improve SVG accessibility
- **Problem:** On `apps/web/app/(public)/dashboards/districts/[map]/page.tsx:71-88`, both `<Segmented>` controls omit `scroll={false}` (unlike `legislators/page.tsx:158`), causing the viewport to jump to the top when toggling `Party` vs `Bills sponsored` or switching chambers—violating design spec §2 & §5. Clicking a district (`line 106`) jumps down to an anchor `#district-...` in the table rather than opening the side panel specified in design spec §5, and SVG `<a>` links lack `aria-label` (relying only on `<title>`).
- **Proposal:** Add `scroll={false}` to both `<Segmented>` controls; add explicit `aria-label` to each SVG `<a href>` path; highlight the targeted table row (`:target`) as a no-JS fallback while opening the district side panel on click when JS is active; and show `—` instead of blank cells (`line 185`) when `s.bills` is null.
- **Expected effect:** Eliminates disorienting scroll resets, brings the map in line with design spec §5, and improves keyboard/screen-reader navigation of SVG districts.

### 6. Guarantee `SourceLine` on every panel (including empty states) and unify its placement
- **Problem:** Several panels omit `SourceLine` altogether or suppress it when empty: `bills/[state]/[session]/[id]/page.tsx` (`How your legislators voted` lines 120-160, empty `Votes` line 208, `Who is behind it` lines 268-281), `(home)/page.tsx` (`Other legislatures` lines 177-194, plus empty arrays passed to `SourceLine` on lines 74, 122, 174), `committees/[id]/page.tsx:131`, `legislators/page.tsx:263`, `people/[id]/page.tsx:256,280`, and `civic/page.tsx` (`Voting` and `Deadlines`). Placement is also inconsistent: `SourceLine` sits *inside* `.box.pad` on `committees/[id]:100` and `legislators:363`, inside `PageShell`'s `meta` on `reps/(index):88`, and *outside* `.box` everywhere else.
- **Proposal:** Render `SourceLine` outside `.box` below every data panel—even when a query returns zero rows (using the adapter's latest successful run timestamp rather than deriving provenance from the returned rows alone).
- **Expected effect:** Satisfies the hard rule ("Every panel shows its as-of time and its source") and lets lobbyists tell the difference between "no hearings scheduled as of 10:00 AM today" vs "the scraper hasn't run".

### 7. Demote uncomputed "Scores" on legislator profiles and enrich bill/member tables
- **Problem:** On `apps/web/app/(public)/people/[id]/page.tsx:171-201`, the `Scores` section occupies prime above-the-fold real estate on every legislator page only to display a single placeholder sentence during the entire pilot, pushing `Bills sponsored` and `Voting record` further down. Meanwhile, `dashboards/figures/[id]/page.tsx:104-120` shows a 1-column member table (`Member` only) and `141-142` renders plain-text stage strings (without `abbr`-aware labels or `<StageBar>`) instead of the standard bill table used on `/bills`.
- **Proposal:** On `/people/[id]`, omit or move `Scores` below `Voting record` whenever `scores === null`; when populated, link `Missed votes` and `Voted with party` directly to the filtered voting record below. On `/dashboards/figures/[id]`, reuse `<StageBar stage={...} abbr={...} />` in bill tables and add `District` and `Chamber` columns to member tables.
- **Expected effect:** Puts actionable data (sponsored bills and votes) first on every legislator profile and makes figure drill-downs consistent with the rest of the app.

### 8. Fix control alignment, active filter clearing, and redundant ARIA/empty headers
- **Problem:**
  - Inline action rows mix bare links with `.btn` buttons, breaking the 36 px baseline rule (design spec §4): `people/[id]/page.tsx:145-149` (`Official website` bare link next to `.btn` contact buttons) and `reps/(index)/page.tsx:93-98` (`Every legislator` bare link next to `Use a different address` button).
  - `legislators/page.tsx:146` uses `type="text"` without a clear button, and only shows `Clear the filters` when zero rows match (`line 202`), not while filters are active. `legislators/page.tsx:340` renders a `Show` button beside `<CommitteeSelect>` even when selection auto-navigates.
  - `bills/[state]/[session]/[id]/page.tsx:182-194` renders the entire action history unpaginated, which can exceed multiple screens on active bills (design spec §4).
  - `hearings/page.tsx:103` has an empty `<th>`; `bills/(index):154-165` omits `scope="col"` while `(home)`, `hearings`, and `bills/[id]` add redundant `role="table"`/`role="row"`/`role="cell"` attributes onto native `<table>` elements.
- **Proposal:** Style action-bar links as `.btn` for uniform 36 px height; add a visible `Clear filters` link whenever filters are active on `/legislators` and `/bills` (including search zero-states); hide progressive-enhancement `Show` buttons with CSS when JS is enabled (or make `<CommitteeSelect>` consistent with `<MenuSelect>`); add `scope="col"` consistently and `<span className="sr-only">Testify</span>` on `/hearings:103`; and add a "Show all N actions" disclosure or pagination on bill history when actions exceed ~25 rows.
- **Expected effect:** Tighter visual rhythm, faster filter reset, cleaner screen-reader output, and better keyboard usability.

### 9. Make "How your legislators voted" jurisdiction-aware and clarify chamber differences
- **Problem:** On `apps/web/app/(public)/bills/[state]/[session]/[id]/page.tsx:120-160`, a reader with a Washington district cookie viewing a Congress bill (or another state's bill) sees `"None of your legislators has a recorded floor vote on this bill yet"`, and on a WA bill's House floor vote, their WA State Senator shows `"Not on this roll call"`.
- **Proposal:** Filter `members` to those belonging to the bill's legislature first; if none match, state that the reader's saved district is outside this legislature (with a link to change address or view `/reps`). When a member serves in the *other* chamber of the same legislature, display `"Senate member"` / `"House member"` (or `"Other chamber"`) instead of `"Not on this roll call"`.
- **Expected effect:** Eliminates false impressions of missed votes and makes multi-state/federal browsing coherent.

### 10. Resolve the missing `/votes` index destination and Home's "Other legislatures" section
- **Problem:** `apps/web/app/(public)/votes/[id]/page.tsx:89` includes `Votes` in the breadcrumb as unlinked text, `apps/web/app/(public)/(home)/page.tsx:125` shows only 6 floor votes with no link to more, and design spec §10 defines `G then V` to go to `Votes`. Separately, Home's `"Other legislatures"` (`page.tsx:177-194`) currently lists Washington itself as plain text instead of excluding `HOME_STATE` or showing the state tile map described in design spec §9.
- **Proposal:** Add a `/votes` index route (keyset-paged recent floor roll calls with legislature/chamber filter, linked from Home's `Recent floor votes` header, `/votes/[id]` breadcrumbs, and `G then V`). On Home, either exclude `HOME_STATE` from `"Other legislatures"` or rename to `"Legislatures"` and render bill counts as links to `/bills?state=...`. *(Adding a public `/votes` index aligns with design spec §10's `G then V` shortcut; confirm inclusion in public nav vs link-only.)*
- **Expected effect:** Removes a broken mental model (`Votes` breadcrumb and `G then V` shortcut) and fixes the self-listing bug on the public home page.

---

### 4. Top 10

1. **Add bill text and version list to the public bill page** (`apps/web/app/(public)/bills/[state]/[session]/[id]/page.tsx`) — Biggest functional gap against design spec §1 & §9 for lobbyists and policy staff.
2. **Fix the 14-day vs 7-day hearings mismatch** (`apps/web/app/(public)/(home)/page.tsx:33,82`, `apps/web/app/(public)/civic/page.tsx:51,90`, `apps/web/app/(public)/hearings/page.tsx:51,75`) — Clicking "All hearings in the next 14 days" currently lands on a 7-day view where later hearings vanish.
3. **Fix the misleading `Send to my legislators` external button on bill pages** (`apps/web/app/(public)/bills/[state]/[session]/[id]/page.tsx:227-230`) — Rename to `Open official comment form` so the button says what it actually does. *(Design-spec §9 update.)*
4. **Add `scroll-x` to `/bills` table and adopt `PageShell` across the four outlier routes** (`apps/web/app/(public)/bills/(index)/page.tsx:153`, `dashboards/[scope]/page.tsx:25`, `dashboards/districts/[map]/page.tsx:55`, `people/[id]/page.tsx:106`, `health/HealthTable.tsx:36,47`) — Immediate mobile layout and frame-consistency fix.
5. **Move the Legislature selector above "Makeup of the legislature" on `/legislators` and add one to `/civic`** (`apps/web/app/(public)/legislators/page.tsx:111-150`, `apps/web/app/(public)/civic/page.tsx`) — Fixes inverted control hierarchy and enables multi-state civic tools.
6. **Add a `Create an account` (`/sign-up`) CTA on `/for-organizations` and a session-aware `Workspace` link in public nav** (`apps/web/app/(public)/for-organizations/page.tsx:77`, `apps/web/app/(public)/layout.tsx:38-40`) — Closes both the new-customer onboarding gap and the public↔workspace return path.
7. **Fix live copy/rendering bugs: `"Former u.s. senator"`, `"1 bills"` / `"1 seats"`, Home listing Washington under `"Other legislatures"`, and unpunctuated last-action sentences** (`people/[id]:118`, `dashboards/districts/[map]:113,125`, `dashboards/figures/[id]:23-29`, `(home)/page.tsx:179`, `bills/[id]:112`).
8. **Make all breadcrumbs clickable via structured `PageShell` items and add missing dynamic `generateMetadata` / `description` exports** (`bills/(index):34,126`, `dashboards/districts/[map]:19`, `committees/[id]:20`, `find:7`, `votes/[id]:89`, and the 8 plain-string `crumbs=` routes).
9. **Enforce `SourceLine` on every panel (even when empty), standardize its placement outside `.box`, and link `billCount` on Home and `publicHearings.length` on Civic** (`(home)/page.tsx:53,74,122,174,177`, `bills/[id]:120,208,268`, `civic:90`, `committees/[id]:100,131`, `legislators:263,363`, `people/[id]:256,280`).
10. **Eliminate the `/find` vs `/reps` duplicate flow and demote the empty pilot `Scores` block on `/people/[id]`** (`apps/web/app/(public)/find/page.tsx`, `apps/web/app/(public)/reps/(index)/page.tsx`, `apps/web/app/(public)/people/[id]/page.tsx:171-201`) — Simplifies the resident entry flow and puts real bills/votes above the fold on every legislator profile.

---

# Part B: Root pages, auth, invite, unsubscribe, and workspace routes (through settings/loading)

*Scope note: This review covers the 31 source files included in the prompt (root layout/auth/invite/unsubscribe/health/not-found and `app/w` through `settings/loading.tsx`). Files not present in the bundle (`settings/page.tsx`, `settings/slack/page.tsx`, `w/page.tsx`, `w/[ws]/votes/[id]/page.tsx`, and `apps/web/components/**`) were not reviewed.*

### 1. Copy changes

### Auth, invitation, and unsubscribe (`sign-up`, `invite/[token]`, `unsubscribe/[token]`)

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| [sign-up/page.tsx:13](../../apps/web/app/sign-up/page.tsx#L13) | `Create your Kestrel account` | `Create an account` | Matches `metadata.title` ([sign-up/page.tsx:4](../../apps/web/app/sign-up/page.tsx#L4)) and the link label on [invite/[token]/page.tsx:87](../../apps/web/app/invite/%5Btoken%5D/page.tsx#L87). |
| [invite/[token]/page.tsx:14](../../apps/web/app/invite/%5Btoken%5D/page.tsx#L14) | `This invitation was sent to a different address. Sign in with that address to accept it.` | `This invitation was sent to {invitation.email}. Sign out and sign in with that address to accept it.` | Names the exact expected address (`design-spec.md` §10: errors name the exact problem) and tells a signed-in user what to do next. |
| [invite/[token]/page.tsx:41](../../apps/web/app/invite/%5Btoken%5D/page.tsx#L41) | `You declined` | `Invitation declined` | Clearer standalone heading; pairs naturally with the workspace name below. |
| [invite/[token]/page.tsx:61-62](../../apps/web/app/invite/%5Btoken%5D/page.tsx#L61-L62) | `As {role?.name.toLowerCase() ?? invitation.role}{invitation.clientName ? \` for ${invitation.clientName}\` : ""}: {role?.help.toLowerCase()}.` | `Role: {role?.name ?? invitation.role}{invitation.clientName ? \` for ${invitation.clientName}\` : ""} — {role?.help}.` | Fixes missing article (`"As admin:"`, `"As editor:"`, `"As client guest:"`) and avoids lowercasing proper nouns if role help text changes. |
| [unsubscribe/[token]/page.tsx:30](../../apps/web/app/unsubscribe/%5Btoken%5D/page.tsx#L30) | `The alert may have been deleted, or you may no longer be in its workspace. Manage your alerts in workspace settings.` | `This alert may have been deleted, or you may no longer be in its workspace. Manage alerts from your workspaces.` *(with link to `/w`)* | Fixes dead end and removes the mismatch with the sidebar label `Your alerts`. |
| [unsubscribe/[token]/page.tsx:39-41](../../apps/web/app/unsubscribe/%5Btoken%5D/page.tsx#L39-L41) | `You will get no more {CADENCE} {CHANNEL} alerts from this rule in {rule.workspaceName}. Your other alerts are unchanged. You can turn it back on in workspace settings.` | `You will no longer get {cadence} {channel} alerts for {rule target} in {rule.workspaceName}. Your other alerts are unchanged. You can turn it back on in Your alerts.` *(linking to `/w/${rule.workspaceSlug}/settings/alerts`)* | Fixes wrong link target (currently points to `/settings`, not `/settings/alerts`), avoids `"daily digest email alerts"`, and names which rule was turned off. |
| [unsubscribe/[token]/page.tsx:50-51](../../apps/web/app/unsubscribe/%5Btoken%5D/page.tsx#L50-L51) | `This turns off one {CADENCE} {CHANNEL} alert rule in {rule.workspaceName}. Your other alerts keep coming.` | `This turns off your {cadence} {channel} alert for {rule target} in {rule.workspaceName}. Your other alerts stay on.` | Tells the user which alert they are pausing before confirming. |

### Workspace creation, layout, and error pages (`CreateWorkspaceForm`, `w/[ws]/layout`, `w/[ws]/not-found`)

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| [CreateWorkspaceForm.tsx:14,16](../../apps/web/app/w/CreateWorkspaceForm.tsx#L14-L16) | `Web address` / `made from the name` | `Web address (optional)` / `cascade-strategies` | Marks the field optional (matching `Note (optional)` in `InviteForm.tsx:52`) and gives a concrete slug example instead of awkward helper prose in the placeholder. |
| [w/[ws]/not-found.tsx:5](../../apps/web/app/w/%5Bws%5D/not-found.tsx#L5) | `Go to your workspaces` | `Back to all tracked bills` *(linking to `/w/${slug}` via `useParams`, falling back to `/w`)* | The user is still inside the workspace layout with the folder tree visible; sending them back to `/w` kicks them out of their current workspace. |
| [w/[ws]/layout.tsx:78](../../apps/web/app/w/%5Bws%5D/layout.tsx#L78) | `No clients yet.` | `No clients yet. Add one in settings.` *(linking to `${base}/settings` for `ws.canManage`)* | Empty state tells managers where to create a client (`design-spec.md` §10). |
| [w/[ws]/layout.tsx:100-103](../../apps/web/app/w/%5Bws%5D/layout.tsx#L100-L103) | `Legislators` → `Followed legislators` | Remove the single-item `Legislators` group header (place `Followed legislators` under the primary tracking group) | Follows `design-spec.md` §10 ("Say it once"): a group heading and its sole item repeat the same word. |
| [w/[ws]/layout.tsx:111-112](../../apps/web/app/w/%5Bws%5D/layout.tsx#L111-L112) | `Amendments` → `Amendment drafts` | Remove the single-item `Amendments` group header | Same single-item repetition as `Legislators`. |

### All tracked bills, Lists, and Clients (`(home)`, `lists/[id]`, `AddBills`, `clients/[id]`)

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| [(home)/page.tsx:80](../../apps/web/app/w/%5Bws%5D/%28home%29/page.tsx#L80) | `You can read this workspace. Ask an owner or admin for edit access.` | `You have read-only access. Ask an owner or admin in Members for edit access.` *(link `Members` to `/w/${ws.slug}/settings`, or name an admin per `design-spec.md` §7)* | Gives a concrete next step so a viewer knows whom to ask. |
| [(home)/page.tsx:84-85](../../apps/web/app/w/%5Bws%5D/%28home%29/page.tsx#L84-L85) | `No bills tracked yet. Make a list in the left column, then paste bill numbers into it.` | `No bills tracked yet. Create a list, then add bill numbers to it.` | Removes spatial direction (`"left column"`, wrong on mobile/screen readers) and aligns verb with `"Create list"` (`layout.tsx:94`). |
| [lists/[id]/page.tsx:71](../../apps/web/app/w/%5Bws%5D/lists/%5Bid%5D/page.tsx#L71) | `You can read this list. Ask an owner or admin for edit access.` | `You have read-only access. Ask an owner or admin in Members for edit access.` *(link `Members`)* | Consistent with `(home)/page.tsx` and actionable. |
| [lists/[id]/page.tsx:80](../../apps/web/app/w/%5Bws%5D/lists/%5Bid%5D/page.tsx#L80) | `This list is empty. Paste bill numbers above to add them.` | `No bills on this list yet. Paste bill numbers above to add them.` | Matches `"No bills tracked yet"` / `"No bills for this client yet"` across the other folder empty states. |
| [lists/[id]/AddBills.tsx:61](../../apps/web/app/w/%5Bws%5D/lists/%5Bid%5D/AddBills.tsx#L61) | `Not added, because the Free plan tracks up to 25 bills: {state.overLimit.join(", ")}.` | `Not added — the Free plan tracks up to 25 bills: {state.overLimit.join(", ")}.` *(plus link to settings/plans for managers)* | Tighter phrasing and clear upgrade path. |
| [clients/[id]/page.tsx:56](../../apps/web/app/w/%5Bws%5D/clients/%5Bid%5D/page.tsx#L56) | `No bills for this client yet. Add bills to one of the client's lists.` | `No bills for this client yet. Assign a list to {client.name}, then add bills to it.` | Current copy assumes a client list already exists without showing or linking to any. |
| Dynamic routes (`lists/[id]`, `clients/[id]`, `bills/[id]`, `drafts/[id]`, `chambers/[id]`) | *(missing `generateMetadata`; tab title defaults to `Kestrel`)* | `"{list.name}"`, `"{client.name}"`, `"{bill.identifier}: {shortTitle}"`, `"{draft.title} — {draft.identifier}"`, `"Makeup of the {head.name}"` | Every detail tab currently reads `"Kestrel"`, making multi-tab legislative work unusable. |

### Workspace bill page & new draft form (`bills/[id]`, `NewDraftForm`)

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| [bills/[id]/page.tsx:99](../../apps/web/app/w/%5Bws%5D/bills/%5Bid%5D/page.tsx#L99) | `No actions are recorded yet.` | `No actions recorded yet.` | Shorter; matches active concise style across empty states (`No votes on this bill yet.`). |
| [bills/[id]/page.tsx:159](../../apps/web/app/w/%5Bws%5D/bills/%5Bid%5D/page.tsx#L159) | `A draft can start once a printed version of the bill has been read.` | `Drafting opens once Kestrel has extracted text from a printed version of this bill.` | In legislative jargon, `"read"` means First/Second/Third Reading, not PDF text extraction. |
| [bills/[id]/page.tsx:243](../../apps/web/app/w/%5Bws%5D/bills/%5Bid%5D/page.tsx#L243) | `Introduced {bill.introducedOn ? formatDate(bill.introducedOn) : "date not published"}` | `Introduced: {bill.introducedOn ? formatDate(bill.introducedOn) : "date not published"}` *(or `<dl>`)* | Without punctuation, `"Introduced date not published"` reads as a broken sentence. |
| [bills/[id]/page.tsx:244](../../apps/web/app/w/%5Bws%5D/bills/%5Bid%5D/page.tsx#L244) | `Last action {bill.lastActionOn ? formatDate(bill.lastActionOn) : "none yet"}` | `Last action: {bill.lastActionOn ? formatDate(bill.lastActionOn) : "none yet"}` *(or `<dl>`)* | Same broken-sentence issue (`"Last action none yet"`). |
| [bills/[id]/NewDraftForm.tsx:23-24](../../apps/web/app/w/%5Bws%5D/bills/%5Bid%5D/NewDraftForm.tsx#L23-L24) | Label `New draft`, placeholder `Title` | Heading `New draft`; label `Draft title`, placeholder `Exempt rural hospitals from section 3` | Separates form heading from field label and gives a realistic legislative example. |

### Chamber makeup (`chambers/[id]`)

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| [chambers/[id]/page.tsx:57](../../apps/web/app/w/%5Bws%5D/chambers/%5Bid%5D/page.tsx#L57) | `No sitting members are recorded for this chamber yet.` | `No sitting members recorded for this chamber yet.` | Tighter, matches other empty states. |
| [chambers/[id]/page.tsx:93](../../apps/web/app/w/%5Bws%5D/chambers/%5Bid%5D/page.tsx#L93) | `{pickedName}: {onCommittee.length} of {seats.length} members highlighted; the chair is ringed.` | When `view === "map"`, omit `; the chair is ringed` (or render the chair ring on `DistrictMap`). | `DistrictMap` ([chambers/[id]/page.tsx:105](../../apps/web/app/w/%5Bws%5D/chambers/%5Bid%5D/page.tsx#L105)) does not receive `ring="chair"`, so the note is currently inaccurate in map view. |

### Amendment drafts (`drafts/(index)`, `drafts/[id]`)

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| [drafts/(index)/page.tsx:31-35](../../apps/web/app/w/%5Bws%5D/drafts/%28index%29/page.tsx#L31-L35) | `No drafts yet. {ws.plan === "firm" && ws.canEdit ? ... : ws.role === "guest" ? ... : "Amendment drafting is part of the Firm plan."}` | Add branch for `ws.plan === "firm" && !ws.canEdit`: `"Only editors and admins can start drafts."` | Bug: Firm-plan viewers are currently told `"Amendment drafting is part of the Firm plan."` even though their workspace is on Firm. |
| [drafts/[id]/page.tsx:104](../../apps/web/app/w/%5Bws%5D/drafts/%5Bid%5D/page.tsx#L104) | `Amendment drafting is part of the Firm plan. This draft is read only.` | `Amendment drafting is part of the Firm plan. This draft is read-only.` | Hyphenate compound adjective `"read-only"`. |
| [drafts/[id]/page.tsx:114](../../apps/web/app/w/%5Bws%5D/drafts/%5Bid%5D/page.tsx#L114) | `Move to the {newer.label}` | `Move draft to {newer.label}` | Avoids awkward `"Move to the 2SHB 1234"` if a version label is a bill code rather than a noun phrase. |
| [drafts/[id]/page.tsx:121](../../apps/web/app/w/%5Bws%5D/drafts/%5Bid%5D/page.tsx#L121) | `The text of this version is not ready yet.` | `The text of this version has not been extracted yet. Open the printed PDF above, or check back shortly.` | Explains why it's missing and gives an immediate fallback. |
| [drafts/[id]/page.tsx:140](../../apps/web/app/w/%5Bws%5D/drafts/%5Bid%5D/page.tsx#L140) | `Base text and line numbers from the Legislature's printed PDF of the {draft.versionLabel}.` | `Source: official printed PDF of {draft.versionLabel} (extracted {asOf}).` | Works for Congress as well as state legislatures, and adds the as-of timestamp required by `AGENTS.md` §8. |
| [drafts/[id]/page.tsx:161](../../apps/web/app/w/%5Bws%5D/drafts/%5Bid%5D/page.tsx#L161) | `The amendment lines as saved now, in a Word file made on Kestrel's worker server.` | `Exports the saved amendment lines as a Word document (.docx). Usually ready within two minutes.` | Removes internal infrastructure jargon (`"Kestrel's worker server"`) and sets a clear expectation. |
| [drafts/[id]/page.tsx:165](../../apps/web/app/w/%5Bws%5D/drafts/%5Bid%5D/page.tsx#L165) | `Make a Word file` | `Export Word file` | Matches `design-spec.md` §8 ("Export") and standard lobbyist terminology. |
| [drafts/[id]/page.tsx:214](../../apps/web/app/w/%5Bws%5D/drafts/%5Bid%5D/page.tsx#L214) | `Comment` | `Post comment` | Clearer verb (`design-spec.md` §10: buttons say what happens). |

### Dashboard & drill-down (`insights`, `insights/bills`)

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| [insights/page.tsx:81,131](../../apps/web/app/w/%5Bws%5D/insights/page.tsx#L81) | `No tracked bills yet.` | `No tracked bills yet. Add bills to a list to populate this table.` | Empty states should say what to do next (`design-spec.md` §10). |
| [insights/page.tsx:94](../../apps/web/app/w/%5Bws%5D/insights/page.tsx#L94) | `Moved forward this week` | `Moved forward (7 days)` | Consistent with the Scoreboard note right below (`"in the last 7 days"`, line 129); `"this week"` implies calendar week. |
| [insights/page.tsx:225](../../apps/web/app/w/%5Bws%5D/insights/page.tsx#L225) | `No odds yet. Kestrel starts estimating odds after the pilot.` | `No enactment odds yet. Enactment estimates are not enabled for this session.` | Removes internal roadmap jargon (`"after the pilot"`). |
| [insights/page.tsx:253](../../apps/web/app/w/%5Bws%5D/insights/page.tsx#L253) | `{m.change >= 0 ? "Up" : "Down"} {Math.abs(Math.round(m.change * 100))} points` | Handle zero (`"No change"`) and singular (`"1 point"` via `plural`). | Fixes `"Up 0 points"` and `"Up 1 points"`. |
| [insights/page.tsx:263](../../apps/web/app/w/%5Bws%5D/insights/page.tsx#L263) | `Open bills with no action in 21 days, while the session runs` | `Open bills with no action in 21 days during session` | More natural legislative English. |
| [insights/bills/page.tsx:19](../../apps/web/app/w/%5Bws%5D/insights/bills/page.tsx#L19) | ``Open bills facing the cutoff: ${q.label ?? ""} (${formatDate(q.on ?? null)})`` | Omit empty colon/parens when `q.label` or `q.on` is absent: e.g. `Open bills facing {q.label} ({date})` or `Open bills facing cutoff` | Avoids dangling `:  ()` if query params are partial. |
| [insights/bills/page.tsx:22](../../apps/web/app/w/%5Bws%5D/insights/bills/page.tsx#L22) | `moved forward this week` | `moved forward in the last 7 days` | Matches `insights/page.tsx:129`. |
| [insights/bills/page.tsx:61](../../apps/web/app/w/%5Bws%5D/insights/bills/page.tsx#L61) | `No bills behind this number now. The dashboard may have refreshed since.` | `No bills match this count now — the dashboard may have refreshed. Return to Dashboard.` *(link to `back`)* | Clearer wording and adds a direct link back. |

### Followed legislators, Reports, and Settings (`people`, `reports`, `settings/InviteForm`, `settings/alerts`)

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| [people/page.tsx:93-94](../../apps/web/app/w/%5Bws%5D/people/page.tsx#L93-L94) | `No one followed yet. Open a legislator's page on the public site and choose Follow. Find your legislators.` *(links to `/reps`)* | `No legislators followed yet. Open a legislator from Legislators and choose Follow.` *(links to `/legislators`)* | Aligns with `settings/alerts/page.tsx:42-43`; lobbyists follow committee chairs and sponsors statewide from `/legislators`, not via a resident address lookup (`/reps`). |
| [people/page.tsx:138-139](../../apps/web/app/w/%5Bws%5D/people/page.tsx#L138-L139) | `Committee assignments carry no date of change in the source data, so they are on each legislator's page, not in this feed.` | `Committee assignments appear on each legislator's page because the source data carries no date of change.` | Clearer cause-and-effect order. |
| [reports/page.tsx:72-73](../../apps/web/app/w/%5Bws%5D/reports/page.tsx#L72-L73) | `Reports are made on Kestrel's worker server and are usually ready within two minutes. Files are kept for members of this workspace only, and for a client's guests when you share them.` | `Reports generate in the background and are usually ready within two minutes. Only workspace members can open them (plus a client's guests when shared).` | Removes engineering jargon (`"Kestrel's worker server"`) and tightens sentence. |
| [reports/page.tsx:108](../../apps/web/app/w/%5Bws%5D/reports/page.tsx#L108) | `A list` *(fallback shown to every viewer/guest)* | Load `folderTree(tx)` for all roles so actual list names appear, falling back to `Deleted list` only if truly absent. | Bug at [reports/page.tsx:54](../../apps/web/app/w/%5Bws%5D/reports/page.tsx#L54): viewers and guests currently see `"A list, A list"` for every filtered report. |
| [reports/page.tsx:165](../../apps/web/app/w/%5Bws%5D/reports/page.tsx#L165) | `Lists (none picked means every tracked bill)` | `Lists (leave unchecked for all tracked bills)` | Clearer instruction for checkboxes. |
| [reports/page.tsx:174](../../apps/web/app/w/%5Bws%5D/reports/page.tsx#L174) | `Positions (none picked means all)` | `Positions (leave unchecked for all positions)` | Consistent with the Lists legend right above. |
| [settings/InviteForm.tsx:40](../../apps/web/app/w/%5Bws%5D/settings/InviteForm.tsx#L40) | `Add a client below first; a client guest reads one client's folder.` | `Add a client in the Clients section first; a client guest can only read one client's folder.` | Avoids brittle spatial phrasing (`"below"`) and makes the restriction unmistakable. |
| [settings/alerts/page.tsx:27](../../apps/web/app/w/%5Bws%5D/settings/alerts/page.tsx#L27) | `Members and settings` | `{ws.canManage ? "Members and settings" : "Members"}` *(or `{ws.name} / Your alerts`)* | Non-managers see `Members` in the sidebar ([layout.tsx:135](../../apps/web/app/w/%5Bws%5D/layout.tsx#L135)), so the breadcrumb disagrees with navigation. |
| [settings/alerts/page.tsx:42-43](../../apps/web/app/w/%5Bws%5D/settings/alerts/page.tsx#L42-L43) | `{ws.name} follows no legislators yet. Open a legislator from Legislators and choose Follow.` | `No legislators followed yet. Open a legislator from Legislators and choose Follow.` | Matches the proposed `people/page.tsx:93` phrasing verbatim. |
| [settings/alerts/page.tsx:48-49](../../apps/web/app/w/%5Bws%5D/settings/alerts/page.tsx#L48-L49) | `These alerts are yours. Other members set their own. An alert covers activity from when the workspace started following, and it stops when anyone unfollows.` | `These alerts go only to you; other members set their own. Alerts cover new activity while the workspace follows a legislator, and stop if anyone unfollows them.` | Clarifies that alerts cover new activity going forward (never backfill) and warns plainly about workspace-wide unfollows. |

---

### 2. Flow and wording consistency

1. **Unsubscribe confirmation sends users to the wrong page (`unsubscribe/[token]/page.tsx`)**
   - After pausing an alert, [unsubscribe/[token]/page.tsx:41](../../apps/web/app/unsubscribe/%5Btoken%5D/page.tsx#L41) links `"workspace settings"` to `/w/${rule.workspaceSlug}/settings` (Members and settings) instead of `/w/${rule.workspaceSlug}/settings/alerts` (`Your alerts`). On an invalid token ([unsubscribe/[token]/page.tsx:30](../../apps/web/app/unsubscribe/%5Btoken%5D/page.tsx#L30)), `"workspace settings"` isn't linked at all.
   - **Fix:** Link to `/w/${rule.workspaceSlug}/settings/alerts` labelled `"Your alerts"`, and link to `/w` (`"your workspaces"`) in the invalid-link state.

2. **Dead ends on the Invitation flow (`invite/[token]/page.tsx`)**
   - **Wrong account dead end:** If a signed-in user clicks `Accept and join` with the wrong email (`?error=email`, [invite/[token]/page.tsx:14,75-80](../../apps/web/app/invite/%5Btoken%5D/page.tsx#L75-L80)), the page tells them to sign in with the invited address, but renders **no Sign out button** (the page sits outside `WorkspaceLayout`).
   - **Invalid and declined dead ends:** Both `!invitation` (lines 31–36) and `query.declined` (lines 38–47) have zero outbound links. Furthermore, `Decline` (line 91) is a plain `<Link href="${here}?declined=1">` that performs no server mutation, contradicting the button label.
   - **Fix:** On `?error=email` (or whenever signed-in email ≠ `invitation.email`), show a `Sign out and switch account` POST button to `/auth/sign-out` redirecting back to `/invite/${token}`. Add outbound links (`Go to Kestrel` / `Your workspaces`, and `Review invitation` on declined). Either make `Decline` a real POST that revokes/declines the invite or relabel it `Not now`.

3. **Broken onboarding path: New workspace → First list → First bill → First alert**
   - **No "Add to list" on workspace Bill pages ([bills/[id]/page.tsx:218-220](../../apps/web/app/w/%5Bws%5D/bills/%5Bid%5D/page.tsx#L218-L220)):** Opening an untracked bill from search or Followed legislators shows `"Not on any list yet."` with no button to add it. Users must remember the bill number, navigate to a list, and paste it into `AddBills`.
   - **No path from Client folder to client lists ([clients/[id]/page.tsx:56](../../apps/web/app/w/%5Bws%5D/clients/%5Bid%5D/page.tsx#L56), [w/[ws]/layout.tsx:90-96](../../apps/web/app/w/%5Bws%5D/layout.tsx#L90-L96)):** An empty client page tells you to `"Add bills to one of the client's lists"`, yet the client page doesn't list its lists and the sidebar `Create list` form has no client picker.
   - **Alerts expectation gap ([settings/alerts/page.tsx](../../apps/web/app/w/%5Bws%5D/settings/alerts/page.tsx)):** The sidebar item is called `Your alerts`, which implies bill/list alerts, yet the page only contains `Followed legislators` with no mention of bill/list alert configuration.
   - **Fix:** Add an `Add to list` control in the bill page aside; show a client's lists (and a client picker on list creation) on client pages/forms; clarify on `Your alerts` where bill/watchlist alerts live (or add them there).

4. **Accidental exits from the workspace into the public site (`people/page.tsx`, `settings/alerts/page.tsx`)**
   - [people/page.tsx:47](../../apps/web/app/w/%5Bws%5D/people/page.tsx#L47) links vote events to `/votes/${i.voteId}` (public site!) instead of `/w/${ws.slug}/votes/${i.voteId}` (used by [bills/[id]/page.tsx:143](../../apps/web/app/w/%5Bws%5D/bills/%5Bid%5D/page.tsx#L143)).
   - [people/page.tsx:116,147](../../apps/web/app/w/%5Bws%5D/people/page.tsx#L116) and [settings/alerts/page.tsx:55](../../apps/web/app/w/%5Bws%5D/settings/alerts/page.tsx#L55) render plain `<Link href="/people/...">` instead of `<PersonName>` (used in [drafts/[id]/page.tsx:151](../../apps/web/app/w/%5Bws%5D/drafts/%5Bid%5D/page.tsx#L151)), kicking the user out of the workspace rather than opening the side panel (`design-spec.md` §4).
   - **Fix:** Link workspace votes to `/w/${ws.slug}/votes/${i.voteId}` (and link vote events in `(home)/page.tsx` ActivityFeed too). Use `<PersonName>` on `people/page.tsx` and `settings/alerts/page.tsx`.

5. **Inconsistent folder views and missing links between related workspace surfaces**
   - `All tracked bills` ([`(home)/page.tsx:69-72`](../../apps/web/app/w/%5Bws%5D/%28home%29/page.tsx#L69-L72)) offers `Activity | Table`; Lists ([`lists/[id]/page.tsx:62-65`](../../apps/web/app/w/%5Bws%5D/lists/%5Bid%5D/page.tsx#L62-L65)) offer `Table | Board`; Clients ([`clients/[id]/page.tsx`](../../apps/web/app/w/%5Bws%5D/clients/%5Bid%5D/page.tsx)) offer `Table` only and don't link to that client's filtered Dashboard (`/w/${ws.slug}/insights?client=${client.id}`).
   - **Orphan route:** `/w/[ws]/chambers/[id]` has no entry point in `w/[ws]/layout.tsx`.
   - **Dashboard nav vs route mismatch:** Free-plan workspaces hide `Dashboard` in the sidebar ([layout.tsx:116](../../apps/web/app/w/%5Bws%5D/layout.tsx#L116)), while `insights/page.tsx:77` expects Free users to land on it and see an upgrade note.
   - **Fix:** Offer consistent `Activity | Table | Board` views across All tracked bills, Lists, and Clients; add a `Dashboard` link on each Client page; decide whether Free workspaces show `Dashboard` in the sidebar with the plan note or gate the route consistently.

6. **Cross-screen wording & hierarchy drift**
   - **Settings vs Members:** Sidebar says `Members` for non-managers ([layout.tsx:135](../../apps/web/app/w/%5Bws%5D/layout.tsx#L135)), `settings/alerts/page.tsx:27` breadcrumb hardcodes `Members and settings`, and `unsubscribe/[token]/page.tsx:30,41` says `workspace settings`.
   - **Follow empty state:** `people/page.tsx:94` links to `/reps` (`Find your legislators`), while `settings/alerts/page.tsx:42` links to `/legislators` (`Legislators`).
   - **7-day window:** `Moved forward this week` ([insights/page.tsx:94](../../apps/web/app/w/%5Bws%5D/insights/page.tsx#L94), [insights/bills/page.tsx:22](../../apps/web/app/w/%5Bws%5D/insights/bills/page.tsx#L22)) vs `in the last 7 days` ([insights/page.tsx:129](../../apps/web/app/w/%5Bws%5D/insights/page.tsx#L129)).
   - **Silent cross-user side effect:** Unfollowing a legislator on [people/page.tsx:154-159](../../apps/web/app/w/%5Bws%5D/people/page.tsx#L154-L159) stops alerts for *every* member in the workspace (as stated only on `settings/alerts/page.tsx:49`), with zero warning on the `Unfollow` control.
   - **Fix:** Standardize all labels per Section 1, align `people/page.tsx` and `settings/alerts/page.tsx` on `/legislators`, and warn before unfollowing that teammates' alerts will stop.

---

### 3. UI/UX proposals

Ranked by impact.

### 1. Give the Amendment Drafting editor full width above the aside
- **Problem:** In [drafts/[id]/page.tsx:118-221](../../apps/web/app/w/%5Bws%5D/drafts/%5Bid%5D/page.tsx#L118-L221), `<DraftEditor>` (which places editable statutory text and the live redline side by side) is nested inside `<div className="aside-layout">`. Subtracting the 320px aside and 48px gap leaves only ~408px per column at 1,240px desktop width, cramping 17–18px serif bill text. `Word export`, `Save title`, and `Save client` also stack as three separate mini-forms in the aside.
- **Proposal:** Place the two-column Edit + Redline panels at full Wide width *above* `<div className="aside-layout">`, keeping Amendment language and Effect statement in the main column below and `Who could offer it` + `Comments` in the aside — matching `docs/spec/design-spec.md` §8. Move `Export` into `PageShell` `actions` beside the status select, and combine `Title` + `Client` into one `Details` form (or auto-save client on select).
- **Expected effect:** ~40% wider columns for reading and redlining statutory text and a cleaner, spec-faithful drafting workspace.
- **Design-spec change required?** No — aligns implementation with `design-spec.md` §8.

### 2. Add an inline "Add to list" control on the workspace Bill page
- **Problem:** In [bills/[id]/page.tsx:216-240](../../apps/web/app/w/%5Bws%5D/bills/%5Bid%5D/page.tsx#L216-L240), the `In this workspace` aside shows `"Not on any list yet."` (or only current lists) with no way to add the bill to a list.
- **Proposal:** For `ws.canEdit` users, add a compact `MenuSelect` (listing workspace lists the bill is not yet on) + `Add` button directly under `In this workspace`.
- **Expected effect:** Turns a 3-page manual copy/paste loop into a single click when tracking bills discovered via Cmd-K search or `Followed legislators`.
- **Design-spec change required?** No (fits within existing aside pattern in §4).

### 3. Add `generateMetadata` to every dynamic workspace route
- **Problem:** [bills/[id]/page.tsx](../../apps/web/app/w/%5Bws%5D/bills/%5Bid%5D/page.tsx), [lists/[id]/page.tsx](../../apps/web/app/w/%5Bws%5D/lists/%5Bid%5D/page.tsx), [clients/[id]/page.tsx](../../apps/web/app/w/%5Bws%5D/clients/%5Bid%5D/page.tsx), [drafts/[id]/page.tsx](../../apps/web/app/w/%5Bws%5D/drafts/%5Bid%5D/page.tsx), and [chambers/[id]/page.tsx](../../apps/web/app/w/%5Bws%5D/chambers/%5Bid%5D/page.tsx) export no metadata, so browser tabs and history all say `"Kestrel"`. [insights/bills/page.tsx:13](../../apps/web/app/w/%5Bws%5D/insights/bills/page.tsx#L13) uses a static `"Dashboard bills"`.
- **Proposal:** Export `generateMetadata` on all six routes returning concise, specific titles (e.g., `HB 1427`, list/client/draft name, and `describe(q)` on `insights/bills`).
- **Expected effect:** Lobbyists working across 10+ concurrent bill and draft tabs can switch tabs by sight and bookmark cleanly.
- **Design-spec change required?** No.

### 4. Make the workspace sidebar collapsible, mobile-friendly, and fix workspace-switcher persistence
- **Problem:** In [w/[ws]/layout.tsx:42-138](../../apps/web/app/w/%5Bws%5D/layout.tsx#L42-L138): (a) the workspace switcher uses a raw `<details className="menu">`, which stays open after navigating to another `/w/[ws]` workspace (since `WorkspaceLayout` stays mounted) and does not dismiss on `Esc` or outside click; (b) `Clients` and `Lists` groups aren't collapsible, and the `New list` form is permanently expanded inside `<nav className="tree">`, pushing `Dashboard`, `Reports`, and `Your alerts` down; (c) there is no mobile drawer/toggle for `<nav className="tree">` at ≤640px; (d) `ws-bar` shows `Sign out` without indicating which account is signed in.
- **Proposal:** Replace `<details className="menu">` with a lightweight client menu that closes on navigation, `Esc`, and outside click. Make `Clients` and `Lists` collapsible (`design-spec.md` §7). Collapse `New list` behind a `+ New list` toggle (with an optional Client select on Firm workspaces). At ≤640px, collapse the folder tree behind a single `Folders` toggle button in `ws-bar`. Display the signed-in user's name/email (muted) beside `Sign out`.
- **Expected effect:** Clean mobile reading at 640px (`design-spec.md` §10 checklist), predictable keyboard/Esc behavior, and faster access to bottom-of-sidebar tools.
- **Design-spec change required?** Minor addition for showing signed-in identity in `ws-bar`; sidebar collapsibility and `New list` trigger match §7.

### 5. Collapse the `AddBills` bulk-paste form once a list has bills
- **Problem:** On [lists/[id]/page.tsx:73-77](../../apps/web/app/w/%5Bws%5D/lists/%5Bid%5D/page.tsx#L73-L77), `<AddBills>` is permanently open above the bill table/board, consuming ~200px above the fold on every visit to an active list.
- **Proposal:** Keep `<AddBills>` expanded when `rows.length === 0`. When `rows.length > 0`, put an `Add bills` button in `PageShell` `actions` that toggles the `<AddBills>` panel open just above the table.
- **Expected effect:** Active lists open directly to the bills and their yellow new-activity highlights instead of a blank textarea.
- **Design-spec change required?** No.

### 6. Standardize container boxes, side-panel links, and `PageShell` across Workspace views
- **Problem:**
  - [insights/bills/page.tsx:53-90](../../apps/web/app/w/%5Bws%5D/insights/bills/page.tsx#L53-L90) bypasses `PageShell`, omits bill count, `<StageBar>`, `<PositionText>`, and `<SourceLine>` (violating `AGENTS.md` §8 and `design-spec.md` §4).
  - [(home)/page.tsx:140](../../apps/web/app/w/%5Bws%5D/%28home%29/page.tsx#L140) and [people/page.tsx:107](../../apps/web/app/w/%5Bws%5D/people/page.tsx#L107) render `<table className="t">` without `.box` and without `<thead>`; [people/page.tsx:142-143](../../apps/web/app/w/%5Bws%5D/people/page.tsx#L142-L143) uses `<aside><h2>` instead of `<aside className="aside"><h3>` and omits `<SourceLine>`.
  - [insights/page.tsx:250](../../apps/web/app/w/%5Bws%5D/insights/page.tsx#L250) renders plain `positionLabel(m.position)` instead of navy/amber `<PositionText />` used in the other four dashboard panels.
  - [people/page.tsx:116,147](../../apps/web/app/w/%5Bws%5D/people/page.tsx#L116) and [settings/alerts/page.tsx:55](../../apps/web/app/w/%5Bws%5D/settings/alerts/page.tsx#L55) use plain links instead of `<PersonName>` (skipping the side panel and party-district suffix).
- **Proposal:** Refactor `insights/bills/page.tsx` onto `PageShell` with `<StageBar>`, `<PositionText>`, and `<SourceLine>`. Wrap activity tables in `<div className="box scroll-x">` with visually hidden `<thead>` (`sr-only`), fix `<aside className="aside"><h3>` and add `<SourceLine>` on `people/page.tsx`, use `<PositionText>` in `movers`, and use `<PersonName>` for all legislator links.
- **Expected effect:** Uniform visual grammar, complete screen-reader table semantics, and every panel displaying its source and as-of time.
- **Design-spec change required?** No — enforces existing `design-spec.md` §4 and `AGENTS.md` §8 rules.

### 7. Replace wrapping client links with a scalable client switcher on Dashboard
- **Problem:** [insights/page.tsx:62-75](../../apps/web/app/w/%5Bws%5D/insights/page.tsx#L62-L75) renders every client as an inline link in the `PageShell` `actions` bar. A firm with 15–30 clients will wrap multiple lines and break the header hierarchy.
- **Proposal:** Use `Segmented` when there are ≤4 clients (per `design-spec.md` §4: 2 to 5 views) and a `MenuSelect` (`All clients` + client list, navigating on selection) when there are >4 clients.
- **Expected effect:** Keeps the Dashboard header single-line and stable regardless of firm size.
- **Design-spec change required?** No — aligns with `design-spec.md` §4.

### 8. Make Chamber committee highlighting immediate and fix its container placement
- **Problem:** On [chambers/[id]/page.tsx:74-89](../../apps/web/app/w/%5Bws%5D/chambers/%5Bid%5D/page.tsx#L74-L89), `View` and `Color` controls apply immediately, but `Highlight committee` requires clicking a separate `Show` submit button. `<SourceLine>` is placed inside `<section className="box pad">` (line 109) instead of outside, and the empty state (line 57) lacks `.empty`.
- **Proposal:** Wrap the committee `MenuSelect` in a tiny client handler that updates `?committee=` immediately on change (keeping `<noscript>` / progressive fallback), move `<SourceLine>` outside `.box`, and add `className="empty"` on the empty state.
- **Expected effect:** Consistent one-click exploration with no extra `Show` step.
- **Design-spec change required?** No — aligns with `design-spec.md` §2 & §4.

### 9. Add safety guards, conditional fields, and consistent accessible labels across forms
- **Problem:**
  - Unassociated `<label>` elements appear above `MenuSelect` in [AddBills.tsx:37](../../apps/web/app/w/%5Bws%5D/lists/%5Bid%5D/AddBills.tsx#L37) and [InviteForm.tsx:33,38](../../apps/web/app/w/%5Bws%5D/settings/InviteForm.tsx#L33), while [NewDraftForm.tsx:27,37](../../apps/web/app/w/%5Bws%5D/bills/%5Bid%5D/NewDraftForm.tsx#L27), [reports/page.tsx:150](../../apps/web/app/w/%5Bws%5D/reports/page.tsx#L150), and [chambers/[id]/page.tsx:78](../../apps/web/app/w/%5Bws%5D/chambers/%5Bid%5D/page.tsx#L78) each use different markup (`<div>`, `<p className="label">`, `<span className="label-inline">`).
  - Destructive actions — `Delete` saved report ([reports/page.tsx:128](../../apps/web/app/w/%5Bws%5D/reports/page.tsx#L128)) and `Unfollow` legislator ([people/page.tsx:156](../../apps/web/app/w/%5Bws%5D/people/page.tsx#L156), which stops teammates' alerts) — fire immediately on one click with no confirmation.
  - [reports/page.tsx:194](../../apps/web/app/w/%5Bws%5D/reports/page.tsx#L194) shows `"Share the files with the client's guests"` even when `Client` is `"No client"`, uses secondary `.btn` instead of `.btn primary` on `Save report` (line 212), and has no way to edit a saved report.
  - [InviteForm.tsx:55](../../apps/web/app/w/%5Bws%5D/settings/InviteForm.tsx#L55) leaves `Send invitations` enabled when `role === "guest"` and `clients.length === 0`.
  - Pending form buttons (`CreateWorkspaceForm`, `AddBills`, `NewDraftForm`, `InviteForm`) disable without changing text or setting `aria-busy`.
- **Proposal:** Standardize a single labelled-field markup for `MenuSelect` (wired via `aria-labelledby`), add inline two-step confirmation for `Delete` report and `Unfollow` (stating that teammates' alerts will stop), reveal the `Share with client's guests` checkbox only when a client is chosen, style `Save report` as `.btn primary`, disable `Send invitations` when guest has no clients, and show `aria-busy` + verb pending text (`Adding…`, `Sending…`).
- **Expected effect:** Accessible form labeling, fewer accidental deletions/unfollows, and clearer form states.
- **Design-spec change required?** No.

### 10. Offer list management actions on Lists and consistent views across Client folders
- **Problem:** [lists/[id]/page.tsx](../../apps/web/app/w/%5Bws%5D/lists/%5Bid%5D/page.tsx) has no way to rename a list, delete it, or assign it to a client. [clients/[id]/page.tsx](../../apps/web/app/w/%5Bws%5D/clients/%5Bid%5D/page.tsx) has no `Activity` or `Board` view and no link to the client's Dashboard or lists.
- **Proposal:** Add a small `List settings` menu in `ListPage` actions (Rename, Assign client, Delete with confirmation). Add `Activity | Table | Board` to `ClientPage` (and `Activity` to `ListPage`, `Board` to `TrackedBills`), plus a `Dashboard` link in `ClientPage` actions.
- **Expected effect:** Lobbyists can maintain lists as priorities shift mid-session and review `"what moved for this client"` directly from the client folder (`design-spec.md` §1).
- **Design-spec change required?** No — aligns with `design-spec.md` §1 and §7.

---

### 4. Top 10

1. **Fix `reports/page.tsx:54,108` list-name bug for viewers and guests:** Load `folderTree(tx)` regardless of `ws.canEdit` so viewers/guests see actual list names instead of `"A list, A list"`.
2. **Fix `unsubscribe/[token]/page.tsx:41` broken link and vague target:** Point the re-enable link to `/w/${rule.workspaceSlug}/settings/alerts` (`Your alerts`), link `/w` on invalid tokens, and name which alert rule is being paused.
3. **Unblock wrong-account dead end and grammar bug on `invite/[token]/page.tsx`:** Add a `Sign out and switch account` button when signed in with the wrong email, add outbound links on invalid/declined states, and fix `"As admin:"` → `"Role: Admin — …"`.
4. **Add inline `Add to list` on `w/[ws]/bills/[id]/page.tsx`:** Let editors add a bill to any workspace list directly from the `In this workspace` aside instead of memorizing numbers and pasting into `AddBills`.
5. **Move the two-column `DraftEditor` above `aside-layout` on `w/[ws]/drafts/[id]/page.tsx`:** Restore full width for side-by-side statutory editing and redline per `design-spec.md` §8, and strip `"Kestrel's worker server"` jargon here and on `reports/page.tsx`.
6. **Add `generateMetadata` to all dynamic workspace routes (`bills/[id]`, `lists/[id]`, `clients/[id]`, `drafts/[id]`, `chambers/[id]`, `insights/bills`):** Replace generic `"Kestrel"` tab titles with the bill number, list, client, or draft name.
7. **Stop ejecting users to the public site from `w/[ws]/people/page.tsx` and `settings/alerts/page.tsx`:** Route vote links to `/w/${ws.slug}/votes/${i.voteId}`, replace plain legislator `<Link>`s with `<PersonName>` (opens side panel), and add a warning confirmation before `Unfollow` stops teammates' alerts.
8. **Fix workspace sidebar navigation and mobile drawer (`w/[ws]/layout.tsx`):** Replace `<details className="menu">` so the workspace switcher closes on navigation/`Esc`, collapse `New list` behind a toggle, add a ≤640px folder drawer, and remove redundant single-item group headings.
9. **Fix remaining bugs and spec drift on `insights`, `insights/bills`, and `drafts/(index)`:** Put `insights/bills/page.tsx` inside `PageShell` with `<StageBar>`, `<PositionText>`, and `<SourceLine>`; replace wrapping client links with `MenuSelect` on `insights/page.tsx`; use `<PositionText>` and fix `"Up 0 points"` / `"after the pilot"` in `movers`; fix the Firm-plan viewer empty state on `drafts/(index)/page.tsx:35`.
10. **Collapse `AddBills` on non-empty lists (`lists/[id]/page.tsx`) and fix `"read"` / date copy on `bills/[id]/page.tsx`:** Show tracked bills immediately above the fold on populated lists, clarify PDF text extraction vs legislative reading on [bills/[id]/page.tsx:159](../../apps/web/app/w/%5Bws%5D/bills/%5Bid%5D/page.tsx#L159), and fix `"Introduced date not published"` / `"Last action none yet"`.

---

# Part C: Workspace settings, Slack, votes, and components A to F

### 1. Copy changes

### Workspace settings (`/w/[ws]/settings`)

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| [`settings/page.tsx:119`](../../apps/web/app/w/%5Bws%5D/settings/page.tsx#L119) | `Change role` | `Save role` | The user already picked a new role in the menu; the button commits it (or remove the button if auto-submitting on select). |
| [`settings/page.tsx:155`](../../apps/web/app/w/%5Bws%5D/settings/page.tsx#L155) | `No open invitations.` | `No pending invitations. Invite someone above.` | Matches "pending invitations" terminology and tells the user what to do next (design spec §10). |
| [`settings/page.tsx:168-169`](../../apps/web/app/w/%5Bws%5D/settings/page.tsx#L168-L169) | `Sent {formatDay(p.createdAt)}. {daysLeft(p.expiresAt)}` | `Sent {formatDay(p.createdAt)}. {daysLeft(p.expiresAt)}.` | Missing trailing period after the second clause. |
| [`settings/page.tsx:211`](../../apps/web/app/w/%5Bws%5D/settings/page.tsx#L211) | `No clients yet. A client folder groups the bills you track for one client.` | `No clients yet. Add a client below to group bills and invite client guests.` | Gives the concrete next step and explains the link to Client guest access. |
| [`settings/page.tsx:236-237`](../../apps/web/app/w/%5Bws%5D/settings/page.tsx#L236-L237) | `One Kestrel account can belong to many workspaces, with a different role in each. Switch between them from the menu at the top of the left column.` | `One Kestrel account can belong to many workspaces, with a different role in each. Switch workspaces from the workspace menu.` | Avoids layout-dependent phrasing ("top of the left column") that is inaccurate on narrow viewports. |
| [`settings/page.tsx:249`](../../apps/web/app/w/%5Bws%5D/settings/page.tsx#L249) | `No subscription. The workspace is on the free plan.` | `No subscription. This workspace is on the Free plan.` | Capitalizes plan name consistently with Advocate/Team/Firm and matches `This workspace` on lines 270–271. |
| [`settings/page.tsx:259`](../../apps/web/app/w/%5Bws%5D/settings/page.tsx#L259) | `The last payment is past due. Stripe will try again; update the payment method in billing.` | `The last payment is past due. Stripe will try again; update your payment method under Manage billing.` | Names the exact button right below (`Manage billing`), matching line 270. |
| [`settings/page.tsx:263`](../../apps/web/app/w/%5Bws%5D/settings/page.tsx#L263) | `The subscription ended. The workspace is on the free plan.` | `The subscription ended. This workspace is on the Free plan.` | Consistent plan capitalization and phrasing. |
| [`settings/page.tsx:268`](../../apps/web/app/w/%5Bws%5D/settings/page.tsx#L268) | `Thank you. The plan changes as soon as Stripe confirms the payment, usually within a minute.` | `Your plan updates as soon as Stripe confirms the payment, usually within a minute.` | Drops filler ("Thank you.") and uses active phrasing. |
| [`settings/page.tsx:317`](../../apps/web/app/w/%5Bws%5D/settings/page.tsx#L317) | `Adds` | `Includes` | Clearer column header in the plans table. |
| [`settings/page.tsx:332`](../../apps/web/app/w/%5Bws%5D/settings/page.tsx#L332) | `Start {PLAN_NAMES[p]}` | `Choose {PLAN_NAMES[p]}` | "Start Firm" reads abruptly; "Choose Firm" states the action clearly. |
| [`settings/page.tsx:344`](../../apps/web/app/w/%5Bws%5D/settings/page.tsx#L344) | `Checkout takes a card on Stripe. A firm that needs to pay by invoice can ask Kestrel to bill it that way.` | `Checkout takes a card on Stripe. To pay by invoice, email <billing email>.` | Removes a dead end by giving the actual contact link. |

### Slack alerts (`/w/[ws]/settings/slack`)

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| [`slack/page.tsx:42`](../../apps/web/app/w/%5Bws%5D/settings/slack/page.tsx#L42) | `Slack` | `Slack alerts` | Matches the page title (`line 45`) and `<title>` (`line 17`). |
| [`slack/page.tsx:48`](../../apps/web/app/w/%5Bws%5D/settings/slack/page.tsx#L48) | `Only owners and admins can connect Slack channels.` | `Only owners and admins can manage Slack channels and alerts.` | Reflects that non-managers also cannot configure alerts. |
| [`slack/page.tsx:50`](../../apps/web/app/w/%5Bws%5D/settings/slack/page.tsx#L50) | `Slack alerts are part of the Team and Firm plans.` | `Slack alerts are included on the Team and Firm plans. View plans in Members and settings.` | Adds a direct next step (link to `/w/[ws]/settings#billing-head`). |
| [`slack/page.tsx:59`](../../apps/web/app/w/%5Bws%5D/settings/slack/page.tsx#L59) | `No channels yet.` | `No Slack channels connected yet. Connect a channel below to post bill alerts.` | Empty state says what to do next (design spec §10). |
| [`slack/page.tsx:103`](../../apps/web/app/w/%5Bws%5D/settings/slack/page.tsx#L103) | `Channel name` | `Channel name (without #)` | Lines 67 and 131 prepend `#`; clarifies so users do not type `#leg-alerts`. |
| [`slack/page.tsx:115`](../../apps/web/app/w/%5Bws%5D/settings/slack/page.tsx#L115) | `Connect` | `Connect channel` | Buttons say what happens (design spec §10) and match heading `Connect a channel`. |
| [`slack/page.tsx:134`](../../apps/web/app/w/%5Bws%5D/settings/slack/page.tsx#L134) | `Lists (none picked means every list, or the client below)` | `Lists (leave unchecked for all lists)` | Currently references "the client below" even when `data.clients.length === 0` and no client menu is rendered. |
| [`slack/page.tsx:153`](../../apps/web/app/w/%5Bws%5D/settings/slack/page.tsx#L153) | `Post when a bill has` | `Events to post` | Avoids a sentence fragment and aligns with alert trigger labels. |
| [`slack/page.tsx:160`](../../apps/web/app/w/%5Bws%5D/settings/slack/page.tsx#L160) | `Posts go out as changes are found, one post per bill.` | `Alerts post as changes are found, one message per bill.` | Keeps "alerts" terminology consistent instead of repeating "post". |
| [`slack/page.tsx:162`](../../apps/web/app/w/%5Bws%5D/settings/slack/page.tsx#L162) | `Save alert` | `Add alert` | Matches the section heading `Add an alert` (`line 123`). |

### Vote page (`/w/[ws]/votes/[id]`)

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| [`votes/[id]/page.tsx:66`](../../apps/web/app/w/%5Bws%5D/votes/%5Bid%5D/page.tsx#L66) | `two thirds of the ${v.chamberSeats} members elected` | `two-thirds of the ${v.chamberSeats} members elected` | Standard hyphenation for fractions (also lines 68 and 70: `two-thirds`, `three-fifths`). |
| [`votes/[id]/page.tsx:194`](../../apps/web/app/w/%5Bws%5D/votes/%5Bid%5D/page.tsx#L194) | `The motion cleared that line by ${margin + 1}.` | `margin === 0 ? "The motion met that threshold with no votes to spare." : \`The motion cleared that line by ${margin} ${margin === 1 ? "vote" : "votes"}.\`` | Off-by-one bug: when 50 are needed and 50 vote Aye, `margin + 1` claims it cleared the line by 1, misleading lobbyists counting swing votes. *(Requires updating the example in `design-spec.md:148`.)* |
| [`votes/[id]/page.tsx:271`](../../apps/web/app/w/%5Bws%5D/votes/%5Bid%5D/page.tsx#L271) | `districts with at least one aye` | `${districtsWithAye.size === 1 ? "district" : "districts"} with at least one aye` | Fixes pluralization when count is 1 (matching line 275). |
| [`votes/[id]/page.tsx:278`](../../apps/web/app/w/%5Bws%5D/votes/%5Bid%5D/page.tsx#L278) | `District tiles: Census TIGER/Line district points, placed by script.` | `District tiles: Census TIGER/Line district locations.` | Removes internal build jargon ("placed by script"). |
| [`votes/[id]/page.tsx:295`](../../apps/web/app/w/%5Bws%5D/votes/%5Bid%5D/page.tsx#L295) | `No member voted against the majority of their party on this roll call.` | `No member broke with their party on this roll call.` | Shorter and matches the section heading `Broke with their party`. |
| [`votes/[id]/page.tsx:392`](../../apps/web/app/w/%5Bws%5D/votes/%5Bid%5D/page.tsx#L392) | `No member matches this filter.` | `No member matches this filter. Show all members.` | Adds a recovery link to clear the filter/search. |

### Workspace picker (`/w`)

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| [`w/page.tsx:20`](../../apps/web/app/w/page.tsx#L20) | `You are not in a workspace yet. Create one below, or accept an invitation.` | When `invitations.length > 0`: `You are not in a workspace yet. Accept an invitation below, or create a new one.` Otherwise: `You are not in a workspace yet. Create one below to start tracking bills.` | Does not tell users with zero invitations to "accept an invitation". |
| [`w/page.tsx:66`](../../apps/web/app/w/page.tsx#L66) | `From {i.inviterName ?? "a member"}` | `Invited by {i.inviterName ?? "a member"}` | Clearer in a headerless table row. |

### Sign-in / Sign-up (`AccountPage`)

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| [`AccountPage.tsx:24-27`](../../apps/web/components/AccountPage.tsx#L24-L27) | `Kestrel accounts are Click accounts. Sign in with the account you use on Click, or make one here; the same account works on both.` | `Sign in with a Click account, or create one below. The same account works on Click and Kestrel.` | Cuts repetition ("Click" appears 5 times across lines 23–31) and uses "create" consistently with the rest of the app. |
| [`AccountPage.tsx:29-30`](../../apps/web/components/AccountPage.tsx#L29-L30) | `Google and Apple will ask you to continue to Click. That is expected: Click runs sign-in for Kestrel, and you come straight back here.` | `If you choose Google or Apple, the prompt will name Click before returning you to Kestrel.` | Shorter and avoids restating the Click relationship. |

### Shared components

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| [`AddressForm.tsx:48`](../../apps/web/components/AddressForm.tsx#L48) | `Looking up` | `Looking up…` | Reads complete as an in-progress state. |
| [`AddressForm.tsx:61`](../../apps/web/components/AddressForm.tsx#L61) | `We send the address to the Census Bureau's geocoder and keep only your district numbers. ` | `We look up your address with the U.S. Census Bureau and keep only your district numbers. ` | Replaces technical term ("geocoder") with plain language. |
| [`BillFilters.tsx:89`](../../apps/web/components/BillFilters.tsx#L89) | `A bill number, such as HB 1427, or words in the title` | `Bill number (HB 1427) or words in the title` | Shorter so it fits without clipping on mobile inputs. |
| [`BillFilters.tsx:144`](../../apps/web/components/BillFilters.tsx#L144) | `Chosen sponsor` | `Selected sponsor` | More natural UI wording. |
| [`BillFilters.tsx:170`](../../apps/web/components/BillFilters.tsx#L170) | `to` | `<span className="sr-only">Last action </span>to` | Gives screen readers a meaningful label for the end-date input. |
| [`Dashboard.tsx:23`](../../apps/web/components/Dashboard.tsx#L23) | `Party unity on roll call votes` | `Party unity on floor roll calls` | Matches the panel note (`DashboardPanels.tsx:220`); committee votes are excluded. |
| [`Dashboard.tsx:53`](../../apps/web/components/Dashboard.tsx#L53) | `Not counted yet: the dashboard job has not run since this panel was added.` | `Not updated yet. Figures will appear after the next scheduled update.` | Removes internal backend jargon ("the dashboard job", "since this panel was added"). |
| [`Dashboard.tsx:66`](../../apps/web/components/Dashboard.tsx#L66) | `Counted {formatDateTime(panel.computedAt)}.` | `Updated {formatDateTime(panel.computedAt)}.` | Plainer English for as-of freshness. |
| [`Dashboard.tsx:175`](../../apps/web/components/Dashboard.tsx#L175) | `Name` | Prop `labelHeading` (`Session`, `Topic`, `Sponsor`, `Committee`) | Generic `Name` is inaccurate for sessions and topics when charts fall back to tables. |
| [`DashboardPanels.tsx:12`](../../apps/web/components/DashboardPanels.tsx#L12) | `Nothing to count yet for this session.` | `No bills recorded for this session yet.` | Literal, plain legislative phrasing. |
| [`DashboardPanels.tsx:28`](../../apps/web/components/DashboardPanels.tsx#L28) | `Trifecta status is not shown: Kestrel does not load the governor yet.` | `Legislative chambers only; governor not yet included.` | Removes ingestion jargon ("does not load the governor"). |
| [`DashboardPanels.tsx:31`](../../apps/web/components/DashboardPanels.tsx#L31) | `No current members are loaded.` | `No current members recorded yet.` | Avoids database/pipeline wording ("are loaded"). |
| [`DashboardPanels.tsx:105`](../../apps/web/components/DashboardPanels.tsx#L105) | `Through <DateText d={through} />, against the same day of earlier sessions` | `Through <DateText d={through} />, compared with the same day of earlier sessions` | Clearer comparison phrasing. |
| [`DashboardPanels.tsx:121`](../../apps/web/components/DashboardPanels.tsx#L121) | `Passed the legislature` | `Passed both chambers` | This component renders both state and Congress dashboards (`line 1`); Congress is not "the legislature". |
| [`DistrictMap.tsx:25`](../../apps/web/components/DistrictMap.tsx#L25) | `No tile layout has been loaded for this chamber yet, so there is no district map.` | `No district map is available for this chamber yet. Use Chamber or Grouped by party instead.` | Drops jargon ("tile layout has been loaded") and gives the next step. |
| [`DistrictMap.tsx:81`](../../apps/web/components/DistrictMap.tsx#L81) | `Not on the map (no district tile):` | `Not placed on the map:` | Avoids internal "district tile" terminology. |
| [`DraftEditor.tsx:58`](../../apps/web/components/DraftEditor.tsx#L58) | `The status did not change.` | `Could not update status. Try again.` | States what failed and the next step. |
| [`DraftEditor.tsx:170`](../../apps/web/components/DraftEditor.tsx#L170) | `Saving` (used for both `"waiting"` and `"saving"`) | `Unsaved` for `"waiting"`, `Saving…` for `"saving"` | Distinguishes the 1s debounce from an active network save. |
| [`DraftEditor.tsx:215`](../../apps/web/components/DraftEditor.tsx#L215) | `Someone else saved this section while you were editing. Their text:` | `Someone else saved this section while you were editing. Edit above to merge and keep your version, or replace it with theirs:` | Explains how to merge when editing is paused for autosave. |
| [`DraftEditor.tsx:218, 221`](../../apps/web/components/DraftEditor.tsx#L218-L221) | `Keep mine` / `Use theirs` | `Keep my version` / `Use their version` | Clearer button labels for a destructive overwrite choice. |
| [`DraftEditor.tsx:248`](../../apps/web/components/DraftEditor.tsx#L248) | `Copy` | `Copy language` | Clarifies what is copied (the numbered lines and effect statement). |
| [`DraftEditor.tsx:262-263`](../../apps/web/components/DraftEditor.tsx#L262-L263) | `The lines are written from the edits, with page and line numbers from the printed bill. Check them against the bill before you send the amendment.` | `Written from your edits using page and line numbers from the printed bill. Check them against the bill before sending.` | Tighter without losing the legal warning. |
| [`ErrorPages.tsx:9`](../../apps/web/components/ErrorPages.tsx#L9) | `There is no page at this address, or the record it named has been removed.` | `There is no page at this address, or the record has been removed.` | More natural phrasing. |
| [`ErrorPages.tsx:11`](../../apps/web/components/ErrorPages.tsx#L11) | `search the bills` | `search bills` | Tighter link text. |
| [`ErrorView.tsx:10`](../../apps/web/components/ErrorView.tsx#L10) | `Something went wrong on our side while building this page.` | `Something went wrong on our side while loading this page.` | Replaces dev phrasing ("building this page"). |
| [`ErrorView.tsx:13`](../../apps/web/components/ErrorView.tsx#L13) | `Load the page again` | `Try again` | Shorter and consistent with [`AccountPage.tsx:6`](../../apps/web/components/AccountPage.tsx#L6) and [`settings/page.tsx:274`](../../apps/web/app/w/%5Bws%5D/settings/page.tsx#L274). |
| [`ErrorView.tsx:17`](../../apps/web/components/ErrorView.tsx#L17) | `Error reference {error.digest}.` | `Error reference: {error.digest}` | Easier to copy/paste without a trailing period attached to the digest. |
| [`FollowAlertForm.tsx:16`](../../apps/web/components/FollowAlertForm.tsx#L16) | `Each roll call they cast a vote in, Aye, Nay, or not voting.` | `Each roll call on their record (Aye, Nay, or not voting).` | Fixes self-contradiction ("cast a vote in … not voting"). |
| [`FollowAlertForm.tsx:64`](../../apps/web/components/FollowAlertForm.tsx#L64) | `How to tell me` | `Where to send alerts` | Matches Kestrel's plain, literal register. |
| [`FollowAlertForm.tsx:79`](../../apps/web/components/FollowAlertForm.tsx#L79) | `Email alerts on legislators start on the Advocate plan.` | `Email alerts on legislators start on the Advocate plan. View plans.` | Adds a link to `/w/[slug]/settings#billing-head` instead of a dead end. |

---

### 2. Flow and wording consistency

1. **Orphaned Slack settings & missing rule management**
   - [`settings/slack/page.tsx:41`](../../apps/web/app/w/%5Bws%5D/settings/slack/page.tsx#L41) puts `Members and settings` as its parent breadcrumb, but [`settings/page.tsx`](../../apps/web/app/w/%5Bws%5D/settings/page.tsx) never links to `/w/[ws]/settings/slack`.
   - Once an admin adds a Slack alert rule on [`settings/slack/page.tsx:120-166`](../../apps/web/app/w/%5Bws%5D/settings/slack/page.tsx#L120-L166), there is no list of rules to view, edit, or delete—only a count (`line 75`) and a nuclear `Turn off` button for the entire channel (`line 81`).
   - **Fix:** Add a Slack alerts link/section in [`settings/page.tsx`](../../apps/web/app/w/%5Bws%5D/settings/page.tsx), and list each channel's active alert rules on [`settings/slack/page.tsx`](../../apps/web/app/w/%5Bws%5D/settings/slack/page.tsx) with individual remove controls.

2. **Dead-end upgrade and billing messages + plan name capitalization**
   - Plan names are capitalized on [`settings/slack/page.tsx:50`](../../apps/web/app/w/%5Bws%5D/settings/slack/page.tsx#L50) (`Team and Firm plans`) and [`FollowAlertForm.tsx:79`](../../apps/web/components/FollowAlertForm.tsx#L79) (`Advocate plan`), but lowercase on [`settings/page.tsx:249,263`](../../apps/web/app/w/%5Bws%5D/settings/page.tsx#L249) (`free plan`).
   - Neither plan gate links to `/w/[ws]/settings#billing-head`, and [`settings/page.tsx:344`](../../apps/web/app/w/%5Bws%5D/settings/page.tsx#L344) tells firms who need invoicing to `"ask Kestrel"` with no link or email address.
   - **Fix:** Always capitalize plan names (`Free`, `Advocate`, `Team`, `Firm`), link every plan gate to `/w/[ws]/settings#billing-head` (or note `"Ask an owner to upgrade"` for non-owners), and add a direct contact/mailto link for invoice billing.

3. **Inconsistent save models for dropdowns and forms**
   - Selecting an option immediately saves/navigates in [`BillTable.tsx:81`](../../apps/web/components/BillTable.tsx#L81) (`PositionSelect`), [`DraftEditor.tsx:48`](../../apps/web/components/DraftEditor.tsx#L48) (`DraftStatusSelect`), and [`BillFilters.tsx:99`](../../apps/web/components/BillFilters.tsx#L99).
   - By contrast, [`settings/page.tsx:108-120`](../../apps/web/app/w/%5Bws%5D/settings/page.tsx#L108-L120) requires an extra `Change role` click per row, and [`votes/[id]/page.tsx:241-249`](../../apps/web/app/w/%5Bws%5D/votes/%5Bid%5D/page.tsx#L241-L249) requires clicking `Show` after picking a committee.
   - Inside [`DraftEditor.tsx`](../../apps/web/components/DraftEditor.tsx), bill sections autosave after 1 second (`line 129`), while the Effect statement only saves `onBlur` (`line 279`).
   - **Fix:** Apply `onChange` auto-submit with `<noscript>` submit fallback for committee highlight and role selects, and give the Effect statement the same 1-second autosave + blur flush as bill sections.

4. **Inconsistent legislator name links and party suffix formatting**
   - Design spec §§2 & 4 specify underlined person name links followed by an unparenthesized party suffix (`D-15`).
   - [`Dashboard.tsx:186-192`](../../apps/web/components/Dashboard.tsx#L186-L192) renders linked names with unparenthesized `D-15`.
   - [`BillTable.tsx:70-73`](../../apps/web/components/BillTable.tsx#L70-L73) renders unlinked sponsor names with unparenthesized `D-15`.
   - [`votes/[id]/page.tsx:350-351,432-435`](../../apps/web/app/w/%5Bws%5D/votes/%5Bid%5D/page.tsx#L432-L435) and [`DistrictMap.tsx:81`](../../apps/web/components/DistrictMap.tsx#L81) render unlinked names with **parenthesized** `(D-15)` (and `changed.members` on line 350 drops the member's title).
   - **Fix:** Introduce one shared `PersonName` component that renders the underlined link (opening the side panel) plus an unparenthesized, party-colored suffix, and use it across `BillTable`, `VotePage`, `DistrictMap`, and `Dashboard`.

5. **Invitation dead end on `/w`**
   - [`w/page.tsx:56-75`](../../apps/web/app/w/page.tsx#L56-L75) lets users `Accept and join` a pending invitation, but provides no `Decline` action and no link to view the full invitation (inviter's note, plan, bill count, expiry—design spec §7).
   - **Fix:** Add a `Decline` form/button alongside `Accept and join` (or link the workspace name to the full invitation page).

6. **Broken escape paths on auth, workspace picker, and error pages**
   - [`AccountPage.tsx:22-23`](../../apps/web/components/AccountPage.tsx#L22-L23) renders `<p className="crumbs">Kestrel, from Click Platforms</p>` *below* `<h1>` with no link to `/`.
   - [`w/page.tsx:17`](../../apps/web/app/w/page.tsx#L17) renders unlinked `eyebrow="Kestrel"` instead of a linked `Kestrel` breadcrumb.
   - [`ErrorView.tsx:15`](../../apps/web/components/ErrorView.tsx#L15) hardcodes `<Link href="/">` with no `home`/`homeLabel` props, so workspace errors eject users to the public home page; [`ErrorPages.tsx:11`](../../apps/web/components/ErrorPages.tsx#L11) still hardcodes public `/bills` even when `home` is a workspace.
   - **Fix:** Move a linked `Kestrel` breadcrumb above `<h1>` on `AccountPage` and `w/page.tsx`, and give `ErrorView` / `NotFoundPage` workspace-aware return and bill-search targets.

7. **Duplicate captions and notices ("Say it once" violations)**
   - [`DashboardPanels.tsx:138/145,157/175,200/194`](../../apps/web/components/DashboardPanels.tsx#L138) passes the same description to both `PanelSection`'s `note` (top right) and `BarChart`'s visible `<figcaption>` (bottom).
   - [`settings/page.tsx:299-300`](../../apps/web/app/w/%5Bws%5D/settings/page.tsx#L299-L300) prints `"Only an owner can change the plan or billing."` twice in a row when `notice === "owner"`.
   - [`settings/page.tsx:100-102`](../../apps/web/app/w/%5Bws%5D/settings/page.tsx#L100-L102) prints `m.email` twice when `m.name` is null.
   - **Fix:** Drop the duplicate visible `<figcaption>` in `BarChart` (retain SVG `<title>` and `sr-only` table `<caption>`), suppress line 300 when `notice === "owner"`, and only render the secondary email `<div className="note">` when `m.name` is non-null.

---

### 3. UI/UX proposals

Ranked from highest to lowest impact.

### 1. Fix Vote page accuracy, traceability, and District map legend
- **Problem:** On [`votes/[id]/page.tsx`](../../apps/web/app/w/%5Bws%5D/votes/%5Bid%5D/page.tsx):
  1. Line 194 reports `margin + 1`, so an exact threshold vote (50 of 50 needed) says `"cleared that line by 1"`.
  2. `Member` (`lines 429-437`) and `changed.members` (`lines 349-352`) are plain text instead of clickable name links; `PartyTable` (`lines 466-468`) and `breaksThisSession` (`line 316`) are unlinked numbers, breaking the hard rule that every count traces to named records.
  3. District map view (`lines 267-280`, [`DistrictMap.tsx`](../../apps/web/components/DistrictMap.tsx)) renders **no color legend** for party, aye/nay shading, party-break outlines, or vacant/non-committee seats.
  4. `OtherVotes` (`lines 566-567`) leaves Aye and Nay blank for voice votes and committee reports without stating why, and `changed.rollCalls` (`line 341`) shows only the date (colliding when two roll calls occur on one day, hiding the motion inside a `title` attribute).
- **Proposal:** Fix the margin calculation (`margin === 0` vs `margin` votes to spare); convert member names to side-panel links; link `PartyTable` counts to filtered `#roll-call` (with party filter); add the active `mode` legend to the District map aside (design spec §5); show the record kind (`Voice vote`, `Committee report`) in `OtherVotes` when not a roll call; include short motion context or chamber/number in `changed.rollCalls` column headers.
- **Expected effect:** Lobbyists get accurate swing-vote math, can click straight from any vote breakdown to a member's profile, and can interpret the district map without guessing.
- **Design-spec change:** Yes—correct the example on `design-spec.md:148` (`57 to 40` with `50 ayes were needed` is 7 above 50, not 8).

### 2. Align sections row-by-row in `DraftEditor` and prevent accidental data loss
- **Problem:** In [`DraftEditor.tsx`](../../apps/web/components/DraftEditor.tsx):
  1. Lines 179–242 render all editable sections in one column and all redlines in a separate column; once heights diverge, sections drift completely out of vertical alignment (and on mobile, all redlines sit below the entire bill).
  2. There is no `beforeunload` guard or `onBlur` flush for pending 1-second debounced section saves (`lines 124-130`).
  3. `storeEffect` (`line 162`) compares against the initial `effect` prop, so editing `"A" -> "B"` and reverting `"B" -> "A"` silently skips saving `"A"`.
  4. Clicking `Undo changes to this section` (`lines 198-202`) immediately wipes edits with no confirmation or undo, and when `n` drops to `0` (`line 195`) the save/error status vanishes.
  5. Global `error` (`line 174`) never clears on later success, and the conflict block (`lines 213-224`) prints raw un-diffed text.
  6. Read-only viewers (`!canEdit`) see both read-only textareas and the redline side by side, plus an empty 4-row textarea for a blank effect statement (`lines 269-280`).
- **Proposal:** Render a two-column grid **row per section** (editor left, redline right; stacked per section below 640 px); flush pending section edits on blur and attach `beforeunload` whenever any section or effect is `"waiting"`/`"saving"`; track `knownEffect` in a ref with 1-second autosave; require a quick inline confirm (or keep a one-step `"Redo"` toast/button) on section undo and keep showing save/error state until confirmed saved; clear `error` on next successful save; render conflict comparison with `<Redline base={texts[s.id]!} text={theirs} />`; for `!canEdit`, render plain text instead of read-only textareas.
- **Expected effect:** Eliminates vertical drift during real multi-section drafting, makes mobile review usable, and stops silent data loss.
- **Design-spec change:** Minor—spec §8 assumes two columns; rendering viewer mode as single-column redline + plain-text effect statement would be a small spec clarification.

### 3. Preserve filters, search inputs, and scroll position on Vote page and Public Bill Filters
- **Problem:**
  1. On [`votes/[id]/page.tsx`](../../apps/web/app/w/%5Bws%5D/votes/%5Bid%5D/page.tsx), the roll-call search form (`lines 381-388`) drops `color` and `committee`, omits `className="btn"` on the submit button, provides no `Clear` link when `q` is set, and jumps to the top of the page; the committee form (`lines 237-250`) drops `filter` and `q` and does not use [`CommitteeSelect.tsx`](../../apps/web/components/CommitteeSelect.tsx) (losing `<noscript>` support). All `Segmented` controls do full navigations rather than scroll-preserving updates (violating design spec §2).
  2. On [`BillFilters.tsx`](../../apps/web/components/BillFilters.tsx), clicking `Chamber` (`lines 58-61`) or `Sort` (`line 62`) uses server `filters` instead of `hrefWith(...)`, discarding unsaved text in `Search`, `from`, or `to`.
  3. Date inputs (`lines 154-186`) set `inputMode="numeric"` for `YYYY-MM-DD`, which hides the `-` hyphen key on iOS keyboards.
- **Proposal:** Pass all active params in Vote page forms, add `#roll-call` action anchor and a `Clear` link for `q`, wire [`CommitteeSelect.tsx`](../../apps/web/components/CommitteeSelect.tsx) with client `onChange` transitions (`scroll: false`) and use client `onNavigate` on Vote page `Segmented` controls. In [`BillFilters.tsx`](../../apps/web/components/BillFilters.tsx), compute `Chamber` and `Sort` destinations via `hrefWith(...)` on click and switch date `inputMode` from `"numeric"` to `"text"` (or accept `YYYYMMDD` / slash formats).
- **Expected effect:** Zero lost filter state, scroll stays anchored when toggling views/filters, and date filtering works on iOS.

### 4. Make dashboard `BarChart` responsive, unclipped, and clickable across the full bar
- **Problem:** In [`Dashboard.tsx:119-165`](../../apps/web/components/Dashboard.tsx#L119-L165), the SVG uses a fixed `viewBox="0 0 650 H"` (`line 137`). On mobile screens (~375 px), labels shrink to ~7.5 px. Names longer than 26–32 characters are hard-truncated (`line 144`) with full text only in an SVG `<title>` (inaccessible on touch/keyboard). Only the value `<text>` (`line 153`) is wrapped in `<a>`, leaving the bar `<rect>` (`line 152`) unclickable. Also [`DashboardPanels.tsx:41-84`](../../apps/web/components/DashboardPanels.tsx#L41-L84) renders `MakeupPanel`'s table outside a `.box.scroll-x` container (inconsistent with `UnityPanel:230` and spec §4).
- **Proposal:** Render `BarChart` rows using a responsive HTML/CSS grid (text label in normal body font that wraps cleanly, proportional bar + tabular value inside a single `<a>` to `figureHref(r.fig.id)`), keeping the `< 20` bills table fallback unchanged and passing `labelHeading` to `FigureTable`. Wrap `MakeupPanel` tables in `.box.scroll-x`.
- **Expected effect:** Dashboard charts stay legible at 640 px and phone widths, committee names are never truncated, and touch targets are dramatically larger.

### 5. Fix Workspace Settings access bugs, table semantics, and destructive-action guardrails
- **Problem:** In [`settings/page.tsx`](../../apps/web/app/w/%5Bws%5D/settings/page.tsx):
  1. Client guests see `People with access 0` (`lines 52, 81`)—misleadingly reporting zero members because `data.members` is empty for guests.
  2. `People with access` (`line 87`) and `Waiting for a reply` (`line 158`) have no `<thead>`/`<th>` headers.
  3. `Remove` (`line 133`), `Resend` (`line 175`), and `Revoke` (`line 181`) lack row-specific `aria-label`s (unlike [`BillTable.tsx:95`](../../apps/web/components/BillTable.tsx#L95)) and execute destructive member/invite removals in a single click with no confirmation.
  4. The `Clients` list (`lines 203-221`) uses an unboxed `<ul>` and unboxed inline form, breaking the page's container rhythm (spec §4).
- **Proposal:** Hide the count span for guests; add `<thead>` headers to both tables; add `aria-label` naming the member/email to `Remove`, `Resend`, and `Revoke`; require confirmation (or inline two-step confirm) before removing a member or revoking an invitation; put the Clients list/form in a `.box` consistent with the other sections.
- **Expected effect:** Accurate guest view, WCAG-compliant table navigation, and protection against accidental member removal.

### 6. Fix Slack alerts heading count, empty-list fieldset, and per-rule controls
- **Problem:** On [`settings/slack/page.tsx`](../../apps/web/app/w/%5Bws%5D/settings/slack/page.tsx):
  1. Line 56 shows `live.length` in the heading while line 64 renders all `connections` (including disabled ones), so `Channels 0` can sit above a 2-row table.
  2. Lines 133–140 render an empty `<fieldset>` when `data.lists.length === 0`.
  3. Line 50 uses `className="note box"` (missing padding compared to `box pad`), and the channel table (`line 62`) omits `<thead>` and channel-specific `aria-label` on `Turn off`.
- **Proposal:** Display `{live.length} active` (or `connections.length`), omit the `Lists` fieldset when `data.lists.length === 0`, add `<thead>` and `aria-label="Turn off #channel"`, use `box pad` on line 50, and display individual alert rules with delete buttons.
- **Expected effect:** Admins can actually audit and maintain Slack alert rules without nuking an entire channel.

### 7. Bring `Board` and `BillTable` into spec parity and reduce horizontal bloat
- **Problem:**
  1. [`Board.tsx:26`](../../apps/web/components/Board.tsx#L26) omits `data-panel-row=""`, so clicking a card does not open the side panel (unlike [`BillTable.tsx:57`](../../apps/web/components/BillTable.tsx#L57)); editors also cannot change positions on the board.
  2. [`Board.tsx:20-22`](../../apps/web/components/Board.tsx#L20-L22) omits jurisdiction `abbr` in `aria-label` and uses `rows[0]?.abbr` for visible headers, breaking on multi-state lists.
  3. [`BillTable.tsx:50,90`](../../apps/web/components/BillTable.tsx#L50) and [`DraftTable.tsx:15,35`](../../apps/web/components/DraftTable.tsx#L15) always render a `Client` column even when no clients exist (non-firm workspaces), wasting horizontal width.
- **Proposal:** Add `data-panel-row=""` to Board cards, replace `aria-label` with `aria-labelledby` pointing to the `<h3>`, only apply state-specific stage names when all rows share one jurisdiction, and hide the `Client` column when the workspace has no clients (or on single-client views).
- **Expected effect:** Consistent side-panel interaction across views and tighter, less horizontally scrollable tables.

### 8. Improve interactive feedback and accessibility in `FollowAlertForm` and `AddressForm`
- **Problem:**
  1. In [`FollowAlertForm.tsx:50-83`](../../apps/web/components/FollowAlertForm.tsx#L50-L83), unchecking `Alert me about {name}` leaves the `Activity` and `How to tell me` checkboxes enabled and checked, creating ambiguity; the submit button (`line 84`) shows no pending text.
  2. In [`AddressForm.tsx:17-32,59`](../../apps/web/components/AddressForm.tsx#L17-L32), `Use my location` gives zero visual feedback during the up-to-10-second geolocation lookup, `locError` lacks `role="alert"`, and `id="address"` (`line 39`) is hardcoded instead of `useId()`.
- **Proposal:** Control the `on` checkbox in `FollowAlertForm` and set `disabled={!on}` on the child fieldsets when unchecked, plus show `Saving…` while pending. In `AddressForm`, track a `locating` boolean to disable and relabel the button (`Finding location…`), add `role="alert"` to `locError`, and use `useId()`.
- **Expected effect:** Clear state feedback during async browser/server calls and full screen-reader error announcements.

### 9. Polish metadata, numeric alignment, and unknown-error handling
- **Problem:**
  1. [`votes/[id]/page.tsx`](../../apps/web/app/w/%5Bws%5D/votes/%5Bid%5D/page.tsx) exports no `generateMetadata`, leaving browser tabs without the bill number and motion.
  2. [`DraftTable.tsx:17,37`](../../apps/web/components/DraftTable.tsx#L17) omits `className="num"` on `Sections changed` (breaking tabular right-alignment per spec §3).
  3. [`AccountPage.tsx:5-7,18`](../../apps/web/components/AccountPage.tsx#L5-L7) silently ignores any `?error=` parameter other than `exchange_failed`.
- **Proposal:** Export `generateMetadata` on `votes/[id]/page.tsx`; add `className="num"` to `DraftTable`'s `Sections changed` header and cell; add a generic fallback error message in `AccountPage` when `query.error` is present but unmapped.
- **Expected effect:** Better multi-tab lobbying workflows, aligned numeric columns, and no silent auth failures.

---

### 4. Top 10

1. **Fix the off-by-one vote margin calculation** (`margin + 1` -> `margin` / exact threshold copy) in [`votes/[id]/page.tsx:193-195`](../../apps/web/app/w/%5Bws%5D/votes/%5Bid%5D/page.tsx#L193-L195) and update the example in `design-spec.md:148`.
2. **Switch `DraftEditor` to row-per-section alignment and fix its data-loss bugs** (on-blur flush + `beforeunload`, `knownEffect` ref with autosave, undo confirmation, redline conflict diff, error clearing) in [`DraftEditor.tsx:90-281`](../../apps/web/components/DraftEditor.tsx#L90-L281).
3. **Link `Members and settings` to `Slack alerts` and list/manage individual Slack rules** in [`settings/page.tsx`](../../apps/web/app/w/%5Bws%5D/settings/page.tsx) and [`settings/slack/page.tsx:53-166`](../../apps/web/app/w/%5Bws%5D/settings/slack/page.tsx#L53-L166).
4. **Make every legislator name a side-panel link with consistent unparenthesized party suffixes, and link `PartyTable` counts** across [`votes/[id]/page.tsx:349-352,429-475`](../../apps/web/app/w/%5Bws%5D/votes/%5Bid%5D/page.tsx#L429-L475), [`BillTable.tsx:70-73`](../../apps/web/components/BillTable.tsx#L70-L73), and [`DistrictMap.tsx:81`](../../apps/web/components/DistrictMap.tsx#L81).
5. **Add the missing color legend to District map view** in [`votes/[id]/page.tsx:267-280`](../../apps/web/app/w/%5Bws%5D/votes/%5Bid%5D/page.tsx#L267-L280) and [`DistrictMap.tsx`](../../apps/web/components/DistrictMap.tsx).
6. **Replace fixed-width SVG text in `BarChart` with responsive HTML/CSS bars and full-bar links** (plus dynamic `FigureTable` column headings and no duplicate `<figcaption>`) in [`Dashboard.tsx:119-203`](../../apps/web/components/Dashboard.tsx#L119-L203) and [`DashboardPanels.tsx:138-200`](../../apps/web/components/DashboardPanels.tsx#L138-L200).
7. **Stop dropping query parameters/typed filters and fix mobile date entry** in [`votes/[id]/page.tsx:237-250,381-388`](../../apps/web/app/w/%5Bws%5D/votes/%5Bid%5D/page.tsx#L237-L250) (using [`CommitteeSelect.tsx`](../../apps/web/components/CommitteeSelect.tsx)) and [`BillFilters.tsx:58-62,159,177`](../../apps/web/components/BillFilters.tsx#L58-L62).
8. **Fix Settings bugs and destructive-action safety** (hide `0` member count for guests, stop duplicating email when `m.name` is null, deduplicate owner billing notice, add `<thead>` and row-specific `aria-label`s + confirmation on `Remove`/`Revoke`, add invoice contact link) in [`settings/page.tsx:78-346`](../../apps/web/app/w/%5Bws%5D/settings/page.tsx#L78-L346).
9. **Remove backend/pipeline jargon and fix dead-end plan gates & invitation/auth flows** across [`Dashboard.tsx:53`](../../apps/web/components/Dashboard.tsx#L53), [`DashboardPanels.tsx:12,28,31,121`](../../apps/web/components/DashboardPanels.tsx#L12), [`DistrictMap.tsx:25`](../../apps/web/components/DistrictMap.tsx#L25), [`FollowAlertForm.tsx:79`](../../apps/web/components/FollowAlertForm.tsx#L79), [`AccountPage.tsx:22-31`](../../apps/web/components/AccountPage.tsx#L22-L31), and [`w/page.tsx:17-75`](../../apps/web/app/w/page.tsx#L17-L75) (add `Decline` on pending invitations).
10. **Add interactive state & a11y fixes in `FollowAlertForm`, `AddressForm`, `Board`, and `ErrorView`** (disable sub-fieldsets when alert is off in [`FollowAlertForm.tsx:50-83`](../../apps/web/components/FollowAlertForm.tsx#L50-L83), add geolocation loading state + `role="alert"` in [`AddressForm.tsx:17-59`](../../apps/web/components/AddressForm.tsx#L17-L59), add `data-panel-row=""` in [`Board.tsx:26`](../../apps/web/components/Board.tsx#L26), and add workspace-aware return links in [`ErrorView.tsx:7-16`](../../apps/web/components/ErrorView.tsx#L7-L16)).

---

# Part D: Components F to T

> **Scope note:** Only `AGENTS.md` (§8), `docs/spec/design-spec.md`, and the 31 files under `apps/web/components/` (`FollowButton.tsx` through `TreeLink.tsx`) were included in this prompt. Routes under `apps/web/app/**` (workspace routes, sign-in/sign-up/invite/unsubscribe pages, and error/not-found pages) were not included and are therefore not reviewed here.

### 1. Copy changes

### `SignInForm` (`apps/web/components/SignInForm.tsx`)

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| `apps/web/components/SignInForm.tsx:63` | `Continue with Google (Click account)` | `Continue with Google` | Drops repeated parenthetical; state `"Sign in with your Click account."` once above or below ("Say it once", design spec §10). |
| `apps/web/components/SignInForm.tsx:66` | `Continue with Apple (Click account)` | `Continue with Apple` | Same as above; keeps button labels scannable. |
| `apps/web/components/SignInForm.tsx:90-94` | `No Click account? Google and Apple make one as you sign in, or create one with email on Click (it opens in a new tab). Then come back to this tab and sign in, and you will land where you were going.` | `No Click account? Continue with Google or Apple to create one, or create one with email on Click (opens in a new tab), then return here to sign in.` | Cuts wordy filler ("make one as you sign in", "and you will land where you were going") while keeping the multi-tab instruction clear. |

### `SearchDialog` (`apps/web/components/SearchDialog.tsx`)

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| `apps/web/components/SearchDialog.tsx:67` | `Search is not working right now. Try again in a minute.` | `Search could not load results. Try again in a moment.` | More literal and accurate than "not working right now". |
| `apps/web/components/SearchDialog.tsx:79` | `Search is not working right now.` | `Search could not load results.` | Matches line 67. |
| `apps/web/components/SearchDialog.tsx:226-230` | `Search by bill number, such as HB 1427 or ESSB 5001, by words in a bill title, or by the name of a legislator or committee.` | `Try a bill number (HB 1427, ESSB 5001), words in a bill title or vote motion, or a legislator or committee name.` | Shorter, and aligns with placeholder at line 164 which includes `votes`. |

### `SidePanel` & `PanelViews` (`apps/web/components/SidePanel.tsx`, `apps/web/components/PanelViews.tsx`)

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| `apps/web/components/SidePanel.tsx:204-208` | `The panel could not load. Open the full page instead.` | `Could not load this summary. Open the full page instead.` | Lobbyists don't refer to the drawer as "the panel". |
| `apps/web/components/SidePanel.tsx:213` | `This record is not available. It may have been removed, or it is not shared with you.` | `This record is unavailable. It may have been removed, or you may not have access to it.` | Clearer, matches workspace permission language. |
| `apps/web/components/PanelViews.tsx:46` | `See all {what} on the full page` | `All {what}` (or `View all {what}`) | The panel header already says `"Open full page"`; shorter link text avoids repeating "full page" on every section. |
| `apps/web/components/PanelViews.tsx:64` | ``Former ${role.toLowerCase()}`` | ``Former ${role.replace(/^U\.S\./, "U.S.").replace(/^(?!U\.S\.)/, ...)}`` (i.e. keep `U.S.` capitalized: `Former U.S. senator`, `Former U.S. representative`) | `role.toLowerCase()` currently renders `"Former u.s. senator"` for former members of Congress. |
| `apps/web/components/PanelViews.tsx:73` | ``Served from ${formatDate(m.since)}.`` | ``First took office ${formatDate(m.since)}.`` | `"Served from Jan 12, 2019."` reads like a truncated date range missing an end date. |
| `apps/web/components/PanelViews.tsx:84` | `, {roleWord(c.role).toLowerCase()}` | Omit when `c.role === "member"` | Currently prints `", member"` on every committee row, unlike `MemberCard.tsx:73` and `PanelViews.tsx:162`. |
| `apps/web/components/PanelViews.tsx:115` | `No bills sponsored as prime sponsor in our records.` | `No prime-sponsored bills recorded.` | Shorter; drops `"in our records"` to match every other empty state in the file. |
| `apps/web/components/PanelViews.tsx:156` | `No members are recorded for this committee.` | `No committee members recorded.` | Matches concise phrasing of line 78 (`No committee seats recorded.`). |
| `apps/web/components/PanelViews.tsx:177` | ` Cancelled` | ` Canceled` | US English consistency across a US legislative tracker. |
| `apps/web/components/PanelViews.tsx:206`, `270` | `No actions are recorded yet.` | `No actions recorded yet.` | Matches `Timeline.tsx:38`. |
| `apps/web/components/PanelViews.tsx:267` | `{stageLabel(bill.stage, bill.abbr)}.` | *(delete)* | Duplicates `<StageBar>` directly above it (line 265), violating "Say it once" (design spec §10). |
| `apps/web/components/PanelViews.tsx:280` | `No sponsors are recorded.` | `No sponsors recorded.` | Matches concise empty-state voice across the file. |
| `apps/web/components/PanelViews.tsx:326` | `Not on any list yet.` | `Not on any list yet.` + action link/button to add to a list | Design spec §10: empty states should say what to do next. |

### `TrackButton`, `FollowButton`, `PositionSelect` (`apps/web/components/`)

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| `apps/web/components/FollowButton.tsx:35` | `Your role in your workspaces cannot follow legislators.` | `Your role cannot follow legislators. Ask a workspace admin for edit access.` | Removes awkward `"in your workspaces"` and tells the viewer what to do next (design spec §7 & §10). |
| `apps/web/components/FollowButton.tsx:63-66` | `Alert off` / `Alert me: ${alert.summary}.` + `Change` | `Alerts off.` / `Alerts: ${alert.summary}.` + `Change alerts` | Status text reads as state rather than a checkbox prompt; link text states where it goes (design spec §2). |
| `apps/web/components/TrackButton.tsx:37` | `Watchlist (new list)` | `Create "Watchlist"` | Verbs say what happens (design spec §10). |
| `apps/web/components/TrackButton.tsx:39` | `Your role here cannot add bills.` | `View-only access. Ask an admin to add bills.` | Clearer and states the next step. |
| `apps/web/components/PositionSelect.tsx:7-9` | `The workspace backs this bill` / `The workspace works against this bill` / `Watch it, no position yet` | `Favor passage` (or `Back this bill`) / `Work against this bill` / `Watching, no position yet` | Removes stiff third-person `"The workspace..."` phrasing; reads like lobbyist language. |
| `apps/web/components/PositionSelect.tsx:62` | `The position did not change` | `Could not save position. Try again.` | Names the failure and next step rather than stating a passive non-event. |

### `InsightPanel`, `RunList`, `MemberCard`, `SeatKeys`, `Keyboard`, `SiteFooter`, `Pager`

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| `apps/web/components/InsightPanel.tsx:34` | `Not counted yet: the dashboard job has not run for this workspace.` | `Not counted yet. Figures appear after the next scheduled update.` | Removes internal engineering jargon (`dashboard job`); AGENTS.md §8 requires plain lobbyist words. |
| `apps/web/components/RunList.tsx:7-10` | `Waiting` / `Being made` / `Could not be made` | `Queued` / `Generating` / `Export failed` | `"Being made"` / `"Could not be made"` sounds unnatural; standard plain terms are clearer. |
| `apps/web/components/RunList.tsx:13` | `Not run yet.` | `No files exported yet.` | Clearer when reused for both report runs and draft Word exports. |
| `apps/web/components/RunList.tsx:25` | `{STATUS[r.status]}, requested {formatDateTime(r.createdAt)}` | `{FORMAT_LABELS[r.format]} — {STATUS[r.status]}, requested {formatDateTime(r.createdAt)}` | Currently omits the file format for queued/running/failed runs, so concurrent Word + PDF exports are indistinguishable. |
| `apps/web/components/MemberCard.tsx:58-60` | `{m.party} ({suffix}), {districtLabel(m)}.` | `{m.party}, {districtLabel(m)}.` (or move `{suffix}` next to the name on line 55 via `PersonName`) | Currently repeats party and district twice (`Democrat (D-15), Legislative District 15.`), violating "Say it once". |
| `apps/web/components/MemberCard.tsx:111` | `Call the office, {phone}` | `Call {phone}` | Shorter button label without an awkward mid-button comma; prevents wrapping in `.row`. |
| `apps/web/components/SeatKeys.tsx:149-150` | `Point at a seat or tab to it to name the member, and click it or press Enter to open their page. Arrow keys move between seats.` | `Select a seat to view the member; arrow keys move between seats.` | Cuts verbose mouse/keyboard boilerplate and works on touch devices too (and stays accurate once clicks open the side panel). |
| `apps/web/components/Keyboard.tsx:120` | `Shortcuts wait while you type in a field.` | `Shortcuts are paused while typing in a field.` | `"wait"` implies keystrokes queue up and fire afterward. |
| `apps/web/components/SiteFooter.tsx:11-12` | `Kestrel shows only data published by legislatures, Congress, and the Census Bureau. Each panel names its source and when we last read it. About our crawler, data health.` | `Data from legislatures, Congress, and the Census Bureau. Each panel names its source and as-of time. About our crawler · Data health` *(Wait — spec §2 avoids middle dots: use `About our crawler, Data health.` or separate footer links inside `<nav aria-label="Site info">`)* | Fixes the sentence fragment (`About our crawler, data health.`) and tightens the copy. |
| `apps/web/components/Pager.tsx:29` | `aria-label="Pages"` | `aria-label="Pagination"` (or accept optional `label` prop) | Clearer landmark name for screen readers. |

---

### 2. Flow and wording consistency

1. **Mouse click vs. keyboard Enter behave differently in `SearchDialog`** (`SearchDialog.tsx:100-103, 193-205` vs. `SidePanel.tsx:109-128`):
   - Pressing `Enter` calls `router.push(resultHref(...))` and navigates to the **full page**.
   - Clicking the exact same `<Link>` with the mouse is intercepted in capture phase by `SidePanelHost` (because the link has no `data-no-panel`), opening the **side panel** instead.
   - **Fix:** Add `data-no-panel` to `SearchDialog`'s `<Link>` elements so both click and Enter navigate to the full page predictably.

2. **Clicking a seat breaks the side-panel model** (`SeatKeys.tsx:70-74` vs. `design-spec.md` §5):
   - Clicking a legislator link anywhere else opens the `SidePanel`, and design spec §5 explicitly specifies that clicking a seat opens the member in the side panel. `SeatKeys` instead calls `window.location.assign(href)`, triggering a full page reload and discarding the user's vote view, color mode, committee filter, and scroll position.
   - **Fix:** Read an optional `SidePanelContext` in `SeatKeys` (falling back to `window.location.assign` only when rendered outside `SidePanelHost`, e.g. reports/tests).

3. **`TrackButton` vs. `FollowButton` diverge on viewer-only workspaces and post-action next steps** (`TrackButton.tsx:32-40` vs. `FollowButton.tsx:33-38, 61-68`):
   - `TrackButton` lists every workspace and displays `"Your role here cannot add bills."` under viewer-only ones. `FollowButton` hides viewer-only workspaces unless the user has zero editable workspaces, then shows `"Your role in your workspaces cannot follow legislators."`
   - After following, `FollowButton` shows an inline alert summary + `"Change"` link (which disappears on reload). After tracking a bill, `TrackButton` shows only a 2.2 s toast with no link to the list, no way to set a position, and no `"Create a new list"` option once at least one list exists (even though `PickButton` has an unused `footer` prop).
   - **Fix:** Standardize both buttons to show editable workspaces first (with a single muted note for read-only workspaces), add a `footer` link in `TrackButton` to open/create lists in the workspace, and load existing alert status on `FollowButton` from the server instead of only showing it transiently after a toggle.

4. **Workspace bill side panel omits core bill context that the public bill side panel shows** (`PanelViews.tsx:252-303` vs. `307-351`):
   - `billPanel` shows the bill summary, last action, and sponsors; `workspaceBillPanel` omits all three, renders workspace positions as read-only `<PositionText>`, and leaves version/draft counts as unlinked text.
   - `billPanel`'s `"See all..."` links lack section anchors (`#sponsors`, `#history`, `#votes`), whereas `workspaceBillPanel` properly links to `?tab=history` and `?tab=votes`. Similarly, `personPanel:110` links `"recent votes"` to `/people/{id}` without an anchor and passes `total={votes.length}` instead of a true total count.
   - **Fix:** Include bill summary, sponsors, and interactive `PositionSelect` / `TrackButton` in `workspaceBillPanel`; link version and draft counts to `?tab=text` and `?tab=drafts`; add `#votes` / `#history` / `#sponsors` anchors in `billPanel` and `personPanel`.

5. **Empty-state phrasing and committee role labels drift across components**:
   - Empty states mix `"No actions recorded yet."` (`Timeline.tsx:38`), `"No actions are recorded yet."` (`PanelViews.tsx:206, 270`), `"No committee seats recorded."` (`MemberCard.tsx:67`, `PanelViews.tsx:78`), `"No members are recorded for this committee."` (`PanelViews.tsx:156`), and `"No bills sponsored as prime sponsor in our records."` (`PanelViews.tsx:115`).
   - Committee role `"member"` is suppressed in `MemberCard.tsx:73` and `PanelViews.tsx:162`, but printed after every committee in `PanelViews.tsx:84`.
   - **Fix:** Standardize on terse past-participle phrasing (`No [items] recorded.` / `No [items] recorded yet.`), omit `member` consistently in `personPanel`, and add concrete next steps to actionable empty states (`RunList`, `workspaceBillPanel`).

6. **Search scope copy conflicts across three places** (`design-spec.md` §4 vs. `SearchDialog.tsx:145, 164` vs. `226-230`):
   - Spec lists `bills, votes, legislators, committees, PACs`. Placeholder lists `bills, votes, legislators, committees`. Idle help text mentions only bills, legislators, and committees (dropping votes).
   - **Fix:** Align placeholder, `aria-label`, and idle help text to the exact entities `/api/search` currently returns.

7. **Dead ends in sign-in and export flows**:
   - `SignInForm.tsx` has no `"Forgot password?"` link for email/password users; anyone who forgets their Click password hits a dead end.
   - `RunList.tsx` shows `"Waiting"` / `"Being made"` for async report/amendment exports with no indication of whether the page auto-updates or needs a reload, and no retry path for failed exports.
   - **Fix:** Add a `"Forgot password?"` link (pointing to Click's reset flow) in `SignInForm.tsx`, and add a refresh/status hint (or lightweight polling) plus format labels in `RunList.tsx`.

8. **Keyboard navigation selectors and side-panel plumbing are disconnected** (`Keyboard.tsx:15` vs. `SidePanel.tsx:13, 60`):
   - `SidePanel.tsx:13` documents `useSidePanel()` specifically for `Keyboard.tsx`'s `J`/`K`/`Enter` row navigation, and clicks target `[data-panel-row]`. `Keyboard.tsx` queries `[data-row]` instead and never calls `useSidePanel()`.
   - **Fix:** Unify on one attribute (`[data-row]` / `[data-panel-row]`) and let `Keyboard.tsx` use `useSidePanel()` or document the exact contract clearly.

---

### 3. UI/UX proposals

Ranked by impact.

### 1. Stop global shortcuts from firing behind `SidePanel` and inside `MenuSelect` (High — Bug / Keyboard)
- **Problem:** `Keyboard.tsx:41` guards only `document.querySelector("dialog[open]")`, but `SidePanel.tsx:299` uses `<div role="dialog" aria-modal="true">`. Pressing `/`, `?`, `J`, `K`, or `G W` while the side panel is open executes on the background page (and opens `SearchDialog` over `SidePanel`). Meanwhile, `MenuSelect.tsx:98-108` typeahead never calls `e.preventDefault()`, so typing `j`, `k`, `g`, or `/` to jump to a dropdown option also fires global shortcuts; and `MenuSelect`/`PickButton` `Escape` handlers don't call `e.stopPropagation()`, closing parent dialogs simultaneously.
- **Proposal:** Check `dialog[open], [role="dialog"][aria-modal="true"]` in `Keyboard.tsx:41`; guard against open `[role="listbox"]` / `[role="menu"]`; call `e.preventDefault()` on `MenuSelect` typeahead and `e.stopPropagation()` on menu `Escape` handlers. Also separate multiple shortcut alternatives in `KeysHelp` (`Keyboard.tsx:103-113`) with `" or "` so `Cmd K` and `/` don't collide visually.
- **Expected effect:** Reliable, conflict-free keyboard workflows for power users and screen-reader users.

### 2. Invalidate `SidePanelHost`'s unbounded cache and add in-panel Back + scroll reset (High — Data correctness / Navigation)
- **Problem:** `SidePanel.tsx:75` caches loaded `PanelContent` in a root-layout `Map` forever. After a user tracks a bill, changes a position, or creates a draft, reopening that bill's side panel displays stale data until a full reload. Also, following a link inside the panel (bill -> sponsor -> committee) replaces history with no in-panel Back button (`SidePanel.tsx:87-90`) and preserves the old `scrollTop`.
- **Proposal:** Clear or TTL-expire the cache on mutations/route refreshes (or remove cross-navigation caching and rely on server speed/abortable fetches); keep a lightweight in-panel history stack with a `"Back"` button in `.panel-bar` while keeping `Close`/`Esc` one-step; reset `.panel-body.scrollTop = 0` on `path` change.
- **Expected effect:** Lobbyists always see current positions/lists in the side panel and can drill from a bill to its sponsor and back without losing context.

### 3. Bring `PositionSelect` up to `MenuSelect` parity (High — Layout stability / Accessibility)
- **Problem:** `PositionSelect.tsx` violates design spec §4 & §10: it omits `.sel-sizer` (changing `Amend` -> `Monitor` shifts table column widths), omits `placeMenu()` (menus on the bottom rows of a table clip off-screen), omits `aria-controls`/`aria-activedescendant`, doesn't reset `active` when opened by click, doesn't sync prop changes, and duplicates `<Toast>` inside `<div className="sel">`.
- **Proposal:** Refactor `PositionSelect` to share the `placeMenu` positioning, `.sel-sizer` width lock, `aria-activedescendant`, and `<Toast>` component (or wrap `MenuSelect` directly with custom class/toast hook). Also add `aria-activedescendant`, `Home`/`End`, and `Tab`-to-close to `MenuSelect.tsx`.
- **Expected effect:** Zero layout shift when updating positions down a bill table, no clipped menus at the bottom of the viewport, and full screen-reader support.

### 4. Make seat charts open the side panel and use roving `tabIndex` (High — Spec compliance / Accessibility)
- **Problem:** `SeatKeys.tsx:70-74` triggers a full reload (`window.location.assign`) instead of opening `SidePanel`. Both `SeatChart.tsx:37` and `PartyGroups.tsx:38` set `tabIndex={0}` on every seat, forcing keyboard users through 98–435 Tab stops to pass a vote visualization. `SeatChart.tsx:47` also renders SVG `<title>`, causing native OS tooltips to collide with Kestrel's custom `.seat-bubble`.
- **Proposal:** Open seats via `SidePanelContext` when available; switch `SeatChart` and `PartyGroups` to roving `tabIndex` (only active/first seat gets `tabIndex={0}`, others `-1`, with arrow keys already wired in `SeatKeys`); remove SVG `<title>` in favor of `aria-label` + `.seat-bubble`.
- **Expected effect:** Instant member inspection on vote pages without losing filter state, one-Tab keyboard traversal past charts, and clean hover bubbles.

### 5. Redesign `Timeline.tsx` for keyboard/touch access, overlapping actions, and mobile width (High — Readability / Accessibility)
- **Problem:** `Timeline.tsx:54` marks the entire SVG `role="img"` (hiding every action and stage from screen readers), dots are unfocusable and rely solely on SVG `<title>` (unusable on mobile/keyboard), multiple actions on the same day stack on identical `(cx, cy)` coordinates, adjacent stage labels collide or clip at edges, and the fixed `1184` px `viewBox` shrinks text to ~4–6 px on 640 px screens.
- **Proposal:** Group same-day actions per lane into a single interactive node (showing count or listing all actions in a `SeatKeys`-style bubble/popover) with keyboard focus and arrow navigation; clamp stage-label `textAnchor` at left/right bounds and stagger colliding labels; wrap the SVG in a horizontally scrollable container on narrow viewports (min-width ~720 px) or switch to a vertical chronological strip under 640 px.
- **Expected effect:** Readable, usable bill timelines on phones and keyboards, and no hidden actions on busy cutoff days.

### 6. Improve `SearchDialog` loading feedback, full-results escape hatch, and keyboard hints (Medium — Search UX)
- **Problem:** `SearchDialog.tsx:60` shows no visible loading indicator while fetching (only `.sr-only`), provides no link to full filtered search results (e.g. `/bills?q=...`) when a query matches more than the top items or returns 0 hits, and uses `<kbd>Up</kbd> <kbd>Down</kbd>` in the footer while `SearchButton` always shows `<kbd>/</kbd>` even on touch-only screens.
- **Proposal:** Show a subtle non-shifting `"Searching…"` text status in the dialog header/footer during `loading`; add a final `"Search all bills for '{q}'"` action when a query is entered; use `data-no-panel` on result links for click/Enter consistency; hide `<kbd>/</kbd>` on `(hover: none)` devices via CSS.
- **Expected effect:** Clear feedback on slower connections and a smooth path from quick-jump search to full bill filtering.

### 7. Prevent accidental single-click untrack/unfollow and sync `PickButton` state (Medium — Error prevention)
- **Problem:** In `PickButton.tsx:59, 102`, when a user has one editable list (or one workspace for Follow), clicking `"✓ Tracking"` or `"✓ Following"` immediately removes the bill/follow with no menu or confirmation — risky if the tracked bill carries workspace notes or positions. `PickButton.tsx:33` also ignores `groups` prop updates, and `FollowButton.tsx:61` injects `.follow-alert-note` inline, shifting neighboring buttons in `MemberCard.tsx:98-119`.
- **Proposal:** Sync `state` when `groups` changes (matching `MenuSelect.tsx:32-36`), show `aria-busy={pending}` during transitions, and when already active (`on === true`), open a tiny menu (`"Tracked in Watchlist"`, `"Remove from Watchlist"`, `"Open list"` / `"Change alerts"`) rather than immediately untracking on click. Move `FollowButton`'s alert status into that menu or a reserved slot so `MemberCard` buttons don't jump.
- **Expected effect:** Prevents accidental data loss on tracked bills and preserves layout stability (design spec §10).

### 8. Fix `Segmented` scroll default, `PageSkeleton` width matching, and `SourceLine` latest-timestamp logic (Medium — Polish / Accuracy)
- **Problem:**
  - `Segmented.tsx:16` defaults to `scroll = true`, contradicting its own comment and design spec §2 ("scroll position stays") whenever a caller omits `scroll={false}`.
  - `PageSkeleton.tsx:6` hardcodes `className="page"` (1,240 px), causing a width jump when loading `reading` (820 px) or `form` (480 px) pages.
  - `SourceLine.tsx:12-16` keeps the **first** item's `asOf` per adapter rather than the **latest** non-null `asOf`, risking stale or blank timestamps on multi-row lists like hearings.
- **Proposal:** Default `Segmented` to `scroll = false`; add `width?: PageWidth` to `PageSkeleton` matching `PageShell`; update `SourceLine` to pick the newest non-null `asOf` per adapter.
- **Expected effect:** Eliminates scroll jumps, loading width shifts, and inaccurate as-of times.

### 9. Polish `SignInForm` accessibility, loading states, and recovery paths (Medium — Auth UX)
- **Problem:** `SignInForm.tsx:88` renders errors without `role="alert"`; buttons disable silently with no `"Signing in…"` label while `busy !== null`; OAuth buttons and the email/password form have no `"or"` separator; raw Supabase error strings leak to users; and there is no `"Forgot password?"` link.
- **Proposal:** Add `role="alert"` to the error paragraph; update active button text while `busy` (`"Redirecting…"`, `"Signing in…"`); add a subtle divider above the email form and a `"Forgot password?"` link; map common Supabase Auth errors to plain language.
- **Expected effect:** Fewer abandoned sign-ins and accessible error reporting.

### 10. Make keyboard shortcuts discoverable and harden `MemberCard` / `TreeLink` / `Toast` details (Low–Medium — Polish)
- **Problem:**
  - `KeysHelp` (`Keyboard.tsx:88`) is hidden behind `?` with no visible entry point anywhere in the UI.
  - `MemberCard.tsx:70` silently truncates committees at 6 (`committees.slice(0, 6)`) with no `"and N more"` line, violating design spec §4 ("No list ends without saying so"), and puts the member name in `<div className="name">` above `<h4>` subheadings.
  - `TreeLink.tsx:18` uses strict `pathname === href` without an `exact` option like `NavLink.tsx:8`.
  - `Toast.tsx:10` dismisses error toasts in 2.2 s (no hover pause), which is too short to read an error message. *(Note: extending error toast duration or adding hover-pause would require updating design spec §4, which currently specifies a flat 2.2 seconds for all toasts.)*
- **Proposal:** Add a `"Keyboard shortcuts (?)"` button in `SiteFooter.tsx`; render `"and N more"` linking to `/people/{id}` in `MemberCard` and make the member name an `<h3>`; add `exact?: boolean` to `TreeLink`; and consider a spec amendment for longer/hover-pausable error toasts (4–5 s).
- **Expected effect:** Better discoverability, clean heading hierarchy, and complete list disclosure.

---

### 4. Top 10

1. **Block global shortcuts when `SidePanel` or menus are open (`Keyboard.tsx:41`, `MenuSelect.tsx:85, 98`, `PickButton.tsx:80`)** — Fixes live interaction bugs where `/`, `J`, `K`, and `G` fire behind the side panel or during dropdown typeahead, and `Esc` closes parent modals.
2. **Fix `SidePanelHost` cache staleness + add in-panel Back & scroll reset (`SidePanel.tsx:75, 87-90`)** — Stops lobbyists from seeing outdated bill positions/lists after edits and makes bill -> sponsor -> committee browsing reversible.
3. **Wire `SeatKeys` to `SidePanel` instead of `window.location.assign` (`SeatKeys.tsx:70-74`)** — Fixes a direct design-spec §5 violation and preserves vote page filters/scroll on seat clicks.
4. **Switch `SeatChart` and `PartyGroups` to roving `tabIndex` and remove SVG `<title>` clash (`SeatChart.tsx:37, 47`, `PartyGroups.tsx:38`)** — Eliminates 98–435 keyboard Tab stops and overlapping native tooltips.
5. **Bring `PositionSelect` to `MenuSelect` parity (`PositionSelect.tsx`)** — Adds `.sel-sizer` (fixes table layout shift), `placeMenu()` (fixes bottom-row clipping), ARIA combobox attributes, prop sync, and shared `<Toast>`.
6. **Upgrade `workspaceBillPanel` and fix `PanelViews` bugs (`PanelViews.tsx:64, 84, 267, 307-351`)** — Fixes `"Former u.s. senator"`, stray `", member"`, duplicate stage label, missing anchors, and adds summary/sponsors/editable position to the workspace bill panel.
7. **Fix `SearchDialog` click-vs-Enter inconsistency and add loading/fallback cues (`SearchDialog.tsx:60, 193, 226-236`)** — Adds `data-no-panel` so mouse and keyboard behave identically, adds visible loading state, full-search fallback, and aligns scope copy.
8. **Make `Timeline.tsx` accessible, collision-safe, and readable at 640 px (`Timeline.tsx:54-91`)** — Fixes screen-reader invisibility, stacked same-day action dots, colliding stage labels, and microscopic mobile text.
9. **Fix `SignInForm` accessibility, busy states, `"Forgot password?"`, and copy (`SignInForm.tsx:62-95`)** — Adds `role="alert"`, button busy states, password recovery link, and strips repeated `(Click account)` clutter.
10. **Fix `Segmented` scroll default, `PageSkeleton` width, `SourceLine` latest `asOf`, and jargon/format copy (`Segmented.tsx:16`, `PageSkeleton.tsx:6`, `SourceLine.tsx:12-16`, `InsightPanel.tsx:34`, `RunList.tsx:7-25`)** — Prevents scroll/width jumps, fixes stale timestamps on multi-item panels, adds file format to pending runs, and replaces `"dashboard job"` / `"Being made"` with plain lobbyist language.

---

# Part E: Components V (VersionDiff, VoteDetail, VotePanel, VoteRecord, Votes)

> **Scope note:** Only 6 source files were included in this prompt (`VersionDiff.tsx`, `VoteDetail.tsx`, `VoteGridTable.tsx`, `VotePanel.tsx`, `VoteRecord.tsx`, and `Votes.tsx`). The workspace routes (`app/w/**`), auth/invite/unsubscribe pages, root pages, and remaining shared components were not present in the message, so this report covers only the 6 included files without guessing at unseen code.

### 1. Copy changes

### `apps/web/components/VersionDiff.tsx`

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| `apps/web/components/VersionDiff.tsx:72` | `Written by a language model ({s.model}) from this version's text.` | `Language-model summary ({s.model}), from this version's text.` | Shorter and scans better when repeated across multiple version rows. |
| `apps/web/components/VersionDiff.tsx:75` | `Text not fetched yet.` | `Text not yet available.` | "Fetched" is crawler jargon; lobbyists care whether text is available. |
| `apps/web/components/VersionDiff.tsx:109` | `No version text fetched yet, so there is nothing to compare.` | `No bill text is available yet to compare.` | Removes crawler jargon ("fetched") and cuts the redundant second clause. |
| `apps/web/components/VersionDiff.tsx:110` | `Only one version has text so far, so there is nothing to compare.` | `Only one version has text so far. A comparison appears once a second version is published.` | States what happens next (design spec section 10) instead of restating the obvious. |
| `apps/web/components/VersionDiff.tsx:158` | `Written by a language model ({note.model}) from the changes below.` | `Language-model summary ({note.model}), from the changes below.` | Matches the shorter phrasing proposed for line 72. |
| `apps/web/components/VersionDiff.tsx:163` | `The comparison of {from.label} and {to.label} is not ready yet.` | `Comparison of {from.label} to {to.label} is not ready yet.` | Tighter and matches the `{a.label} to {b.label}` wording in the switcher on line 130. |
| `apps/web/components/VersionDiff.tsx:167` | `{to.label} has the same text as {from.label}.` | When `from.id === to.id`: `Select two different versions to compare.` (keep current text when `from.id !== to.id`) | Avoids tautological copy (`SHB 1001 has the same text as SHB 1001.`) when a user selects the same version in both menus. |
| `apps/web/components/VersionDiff.tsx:172-173` | `{count(diff.wordsAdded, "word", "words")} added and {count(diff.wordsRemoved, "word", "words")} removed, in {count(diff.hunks.length, "place", "places")}.` | `{count(diff.wordsAdded, "word", "words")} added and {count(diff.wordsRemoved, "word", "words")} removed across {count(diff.hunks.length, "passage", "passages")}.` | "Passages" is clearer legislative language than "places". |

### `apps/web/components/VoteDetail.tsx`

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| `apps/web/components/VoteDetail.tsx:174` | `{districtsWithAye.size} districts with at least one aye` | `{districtsWithAye.size} {districtsWithAye.size === 1 ? "district" : "districts"} with at least one aye` | Fixes singular grammar bug (`1 districts`), matching line 177. |
| `apps/web/components/VoteDetail.tsx:180` | `District tiles: Census TIGER/Line district points, placed by script.` | `District positions approximate geography (U.S. Census TIGER/Line).` | Removes implementation jargon ("placed by script"). |
| `apps/web/components/VoteDetail.tsx:203` | `{breaks.length}` | `{plural(breaks.length, "member", "members")}` | A bare integer beside the heading lacks a unit for visual and screen-reader context. |
| `apps/web/components/VoteDetail.tsx:207` | `No member voted against the majority of their party on this roll call.` | `No member broke with their party on this roll call.` | Uses the standard term ("broke with their party") from the heading and design spec section 10. |
| `apps/web/components/VoteDetail.tsx:246` | `{changed.members.length}` | `{plural(changed.members.length, "member", "members")}` | Matches line 203 and gives the count a unit. |
| `apps/web/components/VoteDetail.tsx:329` | `No member matches this filter.` | When `q` is set: `No member matches "${q}"${filter === "all" ? "" : " with this filter"}.` Otherwise keep current text, and follow both with a `Show all members` link. | Names the active search term (consistent with `VoteRecord.tsx:135`) and tells the user what to do next. |
| `apps/web/components/VoteDetail.tsx:348` | `, broke with party` | `Broke with party` (rendered on a separate `.note` line or cleanly separated, without a leading comma) | Removes awkward leading punctuation after `<VoteMark>` and matches `VoteRecord.tsx:172`. |

### `apps/web/components/VoteGridTable.tsx`

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| `apps/web/components/VoteGridTable.tsx:29` | `No roll calls are recorded for these legislators this session.` | `No roll calls recorded for these legislators this session.` | Tighter and aligns with `VoteRecord.tsx:16`. |
| `apps/web/components/VoteGridTable.tsx:30` | `No older roll calls on this page.` | `No older roll calls.` | Matches `VoteRecord.tsx:133` and removes unnecessary words. |
| `apps/web/components/VoteGridTable.tsx:69` | `No record` | `Other chamber` when the member's chamber differs from `v.chamberName`; `—` (with `aria-label="No vote recorded"`) otherwise | On a district grid (2 Representatives + 1 Senator), two-thirds of cells are cross-chamber votes; "No record" looks like missing data or an unexcused absence. |

### `apps/web/components/VotePanel.tsx`

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| `apps/web/components/VotePanel.tsx:55` | `This was a {vote.recordKind === "voice" ? "voice vote" : "vote without a roll call"}. The chamber recorded no names.` | `{vote.recordKind === "voice" ? "Voice vote" : "Unrecorded vote"}. The chamber recorded no names.` | Shorter, tighter, and closer to design spec section 5 ("one sentence: the chamber recorded no names"). |
| `apps/web/components/VotePanel.tsx:85-86` | `The member-by-member record does not add up to the counts the chamber reported. Alerts for this vote are held until someone checks it.` | `Individual votes do not match the chamber's reported totals. This vote is under review and alerts are paused.` | Plain, credible institutional tone; drops vague "until someone checks it". |
| `apps/web/components/VotePanel.tsx:99-100` | `` `The motion cleared that line by ${margin + 1}.` `` / `` `The motion fell short by ${-(margin ?? 0)}.` `` | `margin === 0`: `The motion met that line with no votes to spare.`; `margin > 0`: `` `The motion cleared that line by ${plural(margin, "vote", "votes")}.` ``; `margin < 0`: `` `The motion fell short by ${plural(-margin, "vote", "votes")}.` `` | Fixes off-by-one error (50 ayes when 50 are needed currently reports "cleared that line by 1") and adds the unit ("votes"). *(Requires fixing the `57` vs `50` = `8` typo in `docs/spec/design-spec.md:148`.)* |
| `apps/web/components/VotePanel.tsx:144-145` | `Chamber view shows every seat, who broke with their party, and the full roll call.` | `<Link href={chamberHref}>Open seat chart and party breaks</Link>` | Links should say where they go (design spec section 2); removes filler and stops repeating "full roll call" right above `<summary>Full roll call</summary>`. |
| `apps/web/components/VotePanel.tsx:157` | `Full roll call ({casts.length})` | When `isReport(vote, casts)` is true: `Committee signatures ({casts.length})`; keep `Full roll call ({casts.length})` for roll calls | Line 69 explicitly states "Signatures on a committee report are not ayes or nays" (AGENTS.md rule 9); calling the disclosure "Full roll call" contradicts it. |
| `apps/web/components/VotePanel.tsx:162` | `Vote` | When `isReport(vote, casts)` is true: `Signature` (keep `Vote` for roll calls) | Same compliance issue as line 157: committee report rows store signatures (`Do pass`, `Do not pass`), not votes. |

### `apps/web/components/VoteRecord.tsx`

| File:line | Current text | Proposed text | Why |
| --- | --- | --- | --- |
| `apps/web/components/VoteRecord.tsx:20` | `No missed roll calls in this session.` | `No excused, absent, or not-voting roll calls in this session.` | "Missed" inaccurately implies unexcused absence and disagrees with the `Not voting` filter label (`VoteDetail.tsx:32`). |
| `apps/web/components/VoteRecord.tsx:117` | `Bill number or title words` | `Bill number or title` | Shorter and more natural ("title words" reads awkwardly). |
| `apps/web/components/VoteRecord.tsx:125` | `Clear the search` | `Clear search` | Concise action label consistent with sentence-case UI controls. |

---

### 2. Flow and wording consistency

1. **Committee report signatures are called a "roll call" and "Vote" right under a disclaimer saying they are neither (`VotePanel.tsx:66-71, 154-179`).**
   - Line 69 tells the reader `"Signatures on a committee report are not ayes or nays."`, then line 71 renders `<RollCall>`, whose summary says `"Full roll call (N)"` and whose column header says `"Vote"`.
   - **Fix:** Pass `isReport` into `RollCall` so committee reports render `Committee signatures (N)` and column header `Signature`.

2. **Legislator names are interactive links in one roll call and dead text in two others (`VoteDetail.tsx:89`, `VotePanel.tsx:169`, `VoteGridTable.tsx:48`).**
   - `VoteDetail.tsx` uses `<PersonName>` (underlined link opening the side panel, per design spec section 4).
   - `VotePanel.tsx:169` renders `<MemberName>` (a plain unlinked `<span>` from `Votes.tsx:69`), even though `c.personId` is already present on line 167.
   - `VoteGridTable.tsx:48` renders raw `{m.name}` with no link, no party suffix, and no chamber/role.
   - **Fix:** Render `<PersonName>` whenever `personId` exists in `VotePanel.tsx` and `VoteGridTable.tsx`, and reserve `MemberName` only as a fallback when `personId` is null.

3. **Empty/non-roll-call cells use three different conventions across vote tables (`VoteGridTable.tsx:69`, `VoteDetail.tsx:267, 398-399`).**
   - `VoteGridTable.tsx:69` prints `No record` (even for cross-chamber votes).
   - `ChangedSidesTable` (`VoteDetail.tsx:267`) leaves the cell blank `""`.
   - `OtherVotes` (`VoteDetail.tsx:398-399`) leaves `Aye` and `Nay` blank `""` for voice votes and committee reports without stating why.
   - **Fix:** Standardize empty/special cells: `Other chamber` or `—` when a legislator is not in that chamber, `Voice vote` / `Unrecorded` / `Committee report` in `OtherVotes` when `recordKind !== "roll_call"`, and `—` for non-applicable cells in `ChangedSidesTable`.

4. **Filter and search forms behave inconsistently and create dead ends (`VersionDiff.tsx:123-154`, `VoteDetail.tsx:145-151, 307-325`, `VoteRecord.tsx:58-69, 102-128`).**
   - `VoteRecord.tsx` uses `next/form` with `scroll={false}`, `role="search"`, auto-submitting `MenuSelect`, and a `Clear search` link.
   - `VoteDetail.tsx` (`EverySeat:145`, `FullRollCall:317`) and `VersionDiff.tsx:135` use native `<form method="get" action="...#anchor">`, causing full-page reloads and scroll jumps; `EverySeat:148` also renders a redundant `Show` button next to an already-navigating `CommitteeSelect`.
   - `FullRollCall` (`VoteDetail.tsx:317-329`) has no `Clear search` link and no `Show all members` link in its empty state—clearing a query requires manually deleting text and resubmitting.
   - `VoteRecord.tsx:130-138` has no `Show all roll calls` reset link inside its empty box when filtered to 0 rows.
   - **Fix:** Use `next/form` with `scroll={false}` and `role="search"` across all filter/search forms, remove `#anchor` hashes from in-panel filter links (`VoteDetail.tsx:314`, `VersionDiff.tsx:127`), remove the redundant `Show` button beside `CommitteeSelect`, and include explicit `Clear` / `Show all` links whenever a filter or query is active or yields zero rows.

5. **Party-break notation differs between the vote page and person page (`VoteDetail.tsx:348`, `VoteRecord.tsx:171-173`).**
   - `VoteDetail.tsx:348` appends `, broke with party` inline after `<VoteMark>` and omits what the party majority voted.
   - `VoteRecord.tsx:171-173` puts `Broke with party; the party voted Aye` on its own `.note` line below `<VoteMark>`.
   - **Fix:** Use the same layout and wording in both places (`Broke with party; party majority voted Aye` on a `.note` line below `<VoteMark>`).

6. **`SourceLine` is missing on two panels and placed inconsistently across the rest (`VersionDiff.tsx:36-85`, `VoteRecord.tsx:75-82, 197`, `VoteDetail.tsx:186, 233, 274, 359, 405`).**
   - `VersionList` (`VersionDiff.tsx:36-85`) renders no `SourceLine` at all.
   - `VoteRecord.tsx` omits `SourceLine` when `!session` (lines 75–82) or when `rows.length === 0` (line 197), directly contradicting AGENTS.md section 8 and `VersionDiff.tsx:101-103`.
   - `VoteDetail.tsx` places `SourceLine` inside `.box`, whereas `VersionDiff.tsx`, `VoteGridTable.tsx`, and `VoteRecord.tsx` place it outside `.box`.
   - **Fix:** Always render `SourceLine` on `VersionList` and on `VoteRecord` empty states, and pick one consistent placement (outside `.box`, immediately beneath it or its `<Pager>`).

7. **Segmented view switch placement differs between sections (`VoteDetail.tsx:126-134` vs `VoteDetail.tsx:303-316` and `VoteRecord.tsx:55-111`).**
   - `EverySeat` puts the `Segmented` view switch inside `.section-head` beside `<h2>`, while `FullRollCall` and `VoteRecord` place it beneath `.section-head`, above `.box` (which is what design spec section 4 specifies: `"Above the box, under its heading"`).
   - **Fix:** Move `EverySeat`'s `Segmented` view switch below `.section-head` so all boxed sections share one visual hierarchy and wrap cleanly at 640 px.

---

### 3. UI/UX proposals

Ranked by impact. Proposals requiring a `docs/spec/design-spec.md` update are explicitly flagged.

### 1. Fix the off-by-one threshold margin calculation in `VotePanel.tsx` *(requires design-spec change)*
- **Problem:** `VotePanel.tsx:97-100` computes `margin = t.aye - need.needed` and displays `margin + 1` (`"The motion cleared that line by ${margin + 1}."`), copying an arithmetic typo in `docs/spec/design-spec.md:148` ("57 to 40" with "50 ayes were needed" written as "cleared that line by 8"). A vote that hits the exact threshold (50 of 50) reports `"The motion cleared that line by 1."`, which misleads lobbyists counting whip margins (0 votes to spare, not 1).
- **Proposal:** Update `docs/spec/design-spec.md:148` from `8` to `7` (`57 - 50 = 7`), and update `VotePanel.tsx:97-100` to render exact margins with units: `"The motion met that line with no votes to spare."` when `margin === 0`, `"The motion cleared that line by N vote(s)."` when `margin > 0`, and `"The motion fell short by N vote(s)."` when `margin < 0`.
- **Expected effect:** Eliminates a factual trust-breaking error on every passed roll call and makes whip margins immediately reliable.

### 2. Make every legislator name interactive (`PersonName`) and enrich `VoteGridTable` context
- **Problem:** In `VotePanel.tsx:169`, every member in the bill page's inline roll call is plain text (`MemberName`) despite `personId` being present. In `VoteGridTable.tsx:48`, legislator column headers are plain names without links, party suffixes, or chamber/role, and vote rows (`VoteGridTable.tsx:58-66`) omit the bill title and vote result (`Passed`/`Failed`), forcing users to click every bill number to know what the vote was about.
- **Proposal:** Replace `<MemberName>` with `<PersonName>` in `VotePanel.tsx:169` when `c.personId` is present. In `VoteGridTable.tsx`, render `<PersonName>` (plus chamber/role sublabel) in `<th>`, include the bill title (muted) and pass/fail tally in the Vote cell (matching `VoteRecord.tsx:157-180`), and replace cross-chamber `"No record"` cells with `"Other chamber"` or `"—"`.
- **Expected effect:** Turns inline roll calls and district vote grids into directly navigable, scannable tools that match design spec section 4 ("names that read as links") without extra round trips.

### 3. Eliminate full-page reloads, scroll jumps, and stale search inputs across vote and diff controls
- **Problem:**
  - `VersionDiff.tsx:123-154` uses raw `<Link href="...#diff">` (no `scroll={false}`) and a native `<form method="get">` instead of `<Segmented scroll={false}>` and `next/form`.
  - `VoteDetail.tsx:145, 317` uses native `<form method="get" action="...#anchor">` and appends `#roll-call` to `Segmented` hrefs (`VoteDetail.tsx:314`) even though `scroll={false}` is passed, causing page jumps.
  - `VoteRecord.tsx:119` and `VoteDetail.tsx:320` use uncontrolled `<input defaultValue={q} />` without `key={q}`: clicking `Clear search` or using browser Back updates the URL and results while leaving the old query text stuck inside the input box.
  - `VoteDetail.tsx:148` shows a redundant `Show` button next to `CommitteeSelect`, and `VoteDetail.tsx:156` offers no one-click `Clear` link when a committee filter is active.
- **Proposal:** Use `next/form` with `scroll={false}` for all filter/search forms; use `<Segmented scroll={false}>` in `VersionDiff.tsx` (without `#diff` hashes, and avoid showing the segmented bar when `steps.length > 5` per design spec section 4); drop `#roll-call` from `VoteDetail.tsx:314`; add `key={q}` to search `<input>`s and use `type="search"`; hide or remove the redundant `Show` button beside `CommitteeSelect`; add a `Clear` link next to the active committee highlight note (`VoteDetail.tsx:156`).
- **Expected effect:** Satisfies design spec section 2 ("Redraw only the panel that changed; scroll position stays") and prevents confusing stale search inputs.

### 4. Fix `VotePanel` `bare` mode duplicate headers and missing `SourceLine` / redundant `Pager` on empty states
- **Problem:**
  - `VotePanel.tsx:54` and `VotePanel.tsx:65` render `{header}` unconditionally, ignoring `bare={true}` on voice votes and committee reports (duplicating the vote page header).
  - `VersionList` (`VersionDiff.tsx:36-85`) has no `SourceLine`, and `VoteRecord.tsx:75-82, 197` hides `SourceLine` when empty, violating AGENTS.md section 8 ("Every panel shows its as-of time and its source").
  - `VoteRecord.tsx:188-196` renders `<Pager>` even when `rows.length === 0`, duplicating the empty message right below `.empty.box` (unlike `VoteGridTable.tsx:24-36`, which returns early).
- **Proposal:** Respect `{bare ? null : header}` in all three branches of `VotePanel.tsx`; pass and render `SourceLine` on `VersionList` and on all `VoteRecord` states; suppress `<Pager>` in `VoteRecord.tsx` when `rows.length === 0`.
- **Expected effect:** Eliminates duplicate headers on voice/report vote pages, brings every panel into compliance with the as-of/source rule, and removes cluttered empty-state footers.

### 5. Make split-district counts and party totals traceable to members (`VoteDetail.tsx`, `VotePanel.tsx`)
- **Problem:** Design spec section 1 states "Every count on a vote page can be traced to named members", and AGENTS.md section 8 requires numbers to link to their underlying records. Currently, split district numbers in `VoteDetail.tsx:178` (`: 15, 22, 43`) and party-table counts in `VotePanel.tsx:133-135` are static text.
- **Proposal:** Link each split district number in `VoteDetail.tsx:178` to `href({ q: s.district, filter: "all" })` (scrolling cleanly to `#roll-call`), and on the vote page link non-zero party-table Aye/Nay/Not-voting totals (or rows) to the matching filtered roll call.
- **Expected effect:** Lets lobbyists and reporters jump from a split district or party tally straight to the exact legislators in one click.

### 6. Disambiguate same-day roll calls in `ChangedSidesTable` and add Result + record kind to `OtherVotes`
- **Problem:**
  - `VoteDetail.tsx:254-256` labels `ChangedSidesTable` columns only with `{formatDate(r.votedOn)}` and puts `r.motion` in a hover-only `title` attribute. When a bill has two roll calls on the same day (common at cutoffs), column headers look identical and are unreadable on touch/keyboard devices.
  - `VoteDetail.tsx:380-403` (`OtherVotes`) omits a `Result` column (`Passed`/`Failed`/`Adopted`/`Not adopted`) and leaves `Aye`/`Nay` blank for voice or unrecorded votes.
- **Proposal:** Render a short truncated motion (or chamber + motion) beneath the date in `ChangedSidesTable` headers (at minimum when two roll calls share a date). In `OtherVotes`, add a `Result` column using `resultWord`, and for `recordKind !== "roll_call"` span the Aye/Nay columns with `"Voice vote"` or `"Unrecorded"` (or `"Committee report"`).
- **Expected effect:** Removes ambiguity during high-volume cutoff days and makes bill vote history readable at a glance.

### 7. Improve mobile layout, table density, and accessibility across diff and roll-call components
- **Problem:**
  - `VersionDiff.tsx:176-197` forces a 2-column side-by-side table inside `scroll-x` at 640 px, making long legislative sentences painful to read on phones. Lines 187 and 191 also emit empty `<p className="note"></p>` nodes whenever `old_at`/`new_at` is null. `<del>` and `<ins>` rely on visual strikethrough/underline without screen-reader prefixes.
  - `VoteDetail.tsx:331-353` (`FullRollCall`) omits `stack` / `data-label` mobile attributes and repeats the district number in a dedicated `District` column right beside `Rep. Name (D-15)` (which already includes `-15`).
  - `VoteRecord.tsx:116-119` uses a hardcoded `id="vq"` (and `VoteDetail.tsx` uses hardcoded section IDs like `#seats`, `#roll-call`), which will collide if a person or vote view is also rendered inside the 480 px side panel. `VoteRecord.tsx:155` is missing `data-label="Date"` on its stacked mobile table.
  - `Votes.tsx:64` does not clamp `needed` to `base` in `VoteBar`, so a threshold exceeding `base` pushes the tick mark outside the bar; `VotePanel.tsx:84` lacks `role="alert"` on the count-mismatch warning; `Votes.tsx:22` falls back to raw snake_case strings for unmapped positions.
- **Proposal:**
  - Add a responsive stacked layout below 640 px for `.t.diff` (showing old then new per hunk), guard `<p className="note">` on `h.old_at`/`h.new_at`, and add visually hidden `"Removed: "` / `"Added: "` labels (or ARIA annotations) around `<del>`/`<ins>`.
  - Use React `useId()` for form control IDs (`vq`) so main pages and side panels never collide; add `data-label="Date"` on `VoteRecord.tsx:155`.
  - In `FullRollCall`, add `stack` + `data-label` support and either make the `District` column sortable or omit redundant repetition.
  - Clamp `VoteBar` tick position with `Math.min(needed, base)`, add `role="alert"` to `VotePanel.tsx:84`, and format unknown keys in `positionWord` by replacing `_` with spaces and sentence-casing.
- **Expected effect:** Meets the design spec's 640 px and keyboard/accessibility checklist (`docs/spec/design-spec.md:272-275`) and prevents subtle DOM ID and layout edge-case bugs.

---

### 4. Top 10

1. **Fix off-by-one margin math in `VotePanel.tsx:97-100`** (and correct the matching typo in `docs/spec/design-spec.md:148`) so hitting the threshold reports 0 votes to spare, not "cleared that line by 1", and include the unit ("votes").
2. **Relabel committee report disclosures in `VotePanel.tsx:157, 162`** from `Full roll call` / `Vote` to `Committee signatures` / `Signature` so the table does not contradict line 69 and AGENTS.md rule 9.
3. **Fix `VotePanel.tsx:54, 65` to respect `bare={true}`** on voice votes and committee reports so the vote page never renders a duplicate header.
4. **Replace unlinked `<MemberName>` and raw `{m.name}` with `<PersonName>`** in `VotePanel.tsx:169` and `VoteGridTable.tsx:48` so every legislator name opens the side panel.
5. **Add missing `<SourceLine>` to `VersionList` (`VersionDiff.tsx:36-85`) and empty states of `VoteRecord.tsx:75-82, 197`** (and suppress the redundant `<Pager>` on empty `VoteRecord` results at line 188) to satisfy AGENTS.md section 8 everywhere.
6. **Upgrade `VoteGridTable.tsx:48, 58-69`** to show bill titles, vote results, member party/chamber in headers, and `"Other chamber"` / `"—"` instead of misleading `"No record"` on cross-chamber votes.
7. **Eliminate full-page reloads and scroll jumps in `VersionDiff.tsx:123-154` and `VoteDetail.tsx:145-151, 307-325`** by using `next/form scroll={false}` and `<Segmented scroll={false}>` without `#anchor` hashes, and removing the redundant `Show` button beside `CommitteeSelect`.
8. **Fix stale search inputs and missing clear/reset links** by adding `key={q}` on search `<input>`s (`VoteRecord.tsx:119`, `VoteDetail.tsx:320`) and adding `Clear` / `Show all` links to `FullRollCall` (`VoteDetail.tsx:317-329`), the committee highlight note (`VoteDetail.tsx:156`), and empty filtered `VoteRecord` states (`VoteRecord.tsx:131`).
9. **Disambiguate same-day roll calls in `ChangedSidesTable` (`VoteDetail.tsx:254-256`) and add Result + voice/unrecorded labels to `OtherVotes` (`VoteDetail.tsx:380-403`)** so multi-vote cutoff days and voice votes are immediately intelligible.
10. **Clean up jargon and grammar bugs across copy**: replace `"fetched"` (`VersionDiff.tsx:75, 109`), `"placed by script"` (`VoteDetail.tsx:180`), `"missed roll calls"` (`VoteRecord.tsx:20`), and fix `"1 districts"` pluralization (`VoteDetail.tsx:174`).
