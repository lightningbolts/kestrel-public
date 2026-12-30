# 0078 Voice and audience

## Context

Earlier site copy described Kestrel poorly for its readers and drifted into system internals—phrases such as `"tables we compute ahead of time"`, `"from one event per change"`, `"built on our servers"`, `"Kestrel's worker server"`, and `"the vote model, which runs after the pilot"`. Copy also varied in voice across pages (mixing `"We have no ... on file"` with `"No ... are recorded"`), left empty states without next steps, and listed deferred post-pilot features on a 2027 pilot pricing page.

`AGENTS.md` section 8 and `docs/spec/design-spec.md` section 10 already set baseline rules for plain wording, sentence case, fixed legislative labels, and "Say it once." They do not define how Kestrel speaks to each audience, how to describe the product without exposing architecture, when to use `"we"` versus `"Kestrel"` versus neutral record voice, how to handle legislative terms or unbuilt features, or how to write page titles and meta descriptions. This decision sets those standards so every person and coding agent writing user-facing copy follows one guide. Where the design spec already sets a rule, this guide references it rather than restating it.

## Decision

### Who reads Kestrel

Kestrel serves two overlapping groups on one shared design (`docs/spec/design-spec.md` section 1): the free public site and paid workspaces owned by Click Platforms LLC.

| Audience | Where they are | What they come for | What they already know | Never make them wade through |
| --- | --- | --- | --- | --- |
| Residents | Public site | Who represents them, how those legislators voted, what a bill does, and how to comment or testify before a hearing | Their street address and the issue they care about; not chamber procedure, biennium numbering, or bill prefixes | Workspace concepts (clients, positions, drafts), technical plumbing (geocoders, databases, caches), or unexplained legislative jargon |
| Reporters and editors | Public site | Exact roll-call tallies, party breaks, legislators who changed sides, sponsors, dates, and primary sources they can cite on deadline | Legislative chambers, hearings, sponsors, and roll-call mechanics | Editorializing, loaded verbs (`flip-flopped`, `defected`), unsourced counts, or marketing copy on record pages |
| Advocates (public-site users) | Public site | Bill status, upcoming public hearings, testimony sign-up links, and legislator contact details | Their issue area and basic bill stages, often in only one state | Dead-end empty states, mismatched hearing windows, or paywalls on public records |
| Lobbyists and firm analysts | Paid workspace | What moved since they last looked, for which client, upcoming cutoffs, committee calendars, and who to call before a vote | Legislative vocabulary cold (`biennium`, `cutoff`, `substitute`, `engrossed`, `executive session`, `roll call`, `Rules`) | Basic civics explainers, filler introductions, or descriptions of Kestrel's servers and database tables |
| Policy staff and lawyers | Paid workspace | Exact bill text, version diffs, strike-and-insert amendment language, redlines, and committee history | Statutory drafting conventions and session rules | Imprecise paraphrases presented as official text, or missing version labels |
| Government-affairs directors and campaign staff | Paid workspace | Portfolio status by stage, committee, and cutoff; team ownership and positions; reliable alerts; member vote records for outreach | Legislative strategy and team tracking workflows | Internal data-model jargon (`one event per change`) or unbuilt features sold as live |
| Client-relations staff and client guests | Paid workspace | Clean, client-scoped bill lists and scheduled PDF or Word reports safe to hand directly to a client | The client's priorities; client guests may know less legislative shorthand than a lobbyist | Other clients' data, internal firm jargon, or editor and admin controls they cannot use |

**Public vs. workspace copy (new).** Public pages write so a resident can act and a reporter can verify, explaining specialist terms briefly where a resident would stumble. Public pages never mention workspace features except on `/for-organizations` and the single bottom band on the home page (`docs/spec/design-spec.md` section 9). Workspace pages speak peer-to-peer to working government-affairs teams: terse, operational, and direct about ownership, positions, cutoffs, and next actions.

### Voice

1. **Direct and factual.** Put the count, date, outcome, or action first.
   - Do: `No public hearings are scheduled in the next 7 days.`
   - Don't: `There are currently no upcoming public hearings available to view at this time.`
2. **Record-clerk plain.** Write like a legislative clerk or a careful statehouse reporter—literal words, no hype, no slogans, no filler (`AGENTS.md` section 8; `docs/spec/design-spec.md` section 10).
   - Do: `Track bills as a team, get alerts when they move, and send scheduled client reports.`
   - Don't: `Supercharge your government-affairs workflow with real-time legislative intelligence.`
3. **Reader-centered, never system-centered.** State what the reader gets or can do, never how Kestrel's servers, tables, or models work underneath.
   - Do: `Reports are usually ready within two minutes.`
   - Don't: `Reports are made on Kestrel's worker server and are usually ready within two minutes.`
4. **Neutral on politics, concrete on process.** State votes, party breaks, and bill stages without commentary or loaded language (`docs/spec/design-spec.md` section 10).
   - Do: `57 to 40. Three Democrats voted nay.`
   - Don't: `Passed easily despite three Democratic defectors.`
5. **Economical.** Follow "Say it once" (`docs/spec/design-spec.md` section 10): delete any sentence that repeats a heading, button, or control beside it.
   - Do: `Search by bill number (such as HB 1427) or title words.`
   - Don't: `Search by bill number, such as HB 1427, or by words in the title. Narrow the list by legislature, chamber, stage, subject, sponsor, or the date of the last action.`

### Rules

Rules marked `(spec)` point to existing requirements in `AGENTS.md` or `docs/spec/design-spec.md`. Rules marked `(new)` are added by this decision.

1. **Describing what Kestrel does (new).** Describe the outcome for the reader—finding a legislator, checking a roll call, tracking bills for a client, getting alerts without duplicates, producing a PDF or Word report. Never mention worker servers, precomputed tables, caches, pipelines, adapters, event tables, schemas, or ML models in user-facing copy. Only technical operator pages (`/bot` and `/health`) may name HTTP headers, crawl rates, and health checks.
2. **Headings (spec + new).** Use sentence case and "Say it once" (`docs/spec/design-spec.md` sections 3 and 10). Use short noun phrases for record sections (`History`, `Votes`, `Committees`, `Saved reports`) and direct verb phrases for action sections (`Contact your legislators`, `Save a report`). Make sibling headings parallel (`How they voted in the legislature` and `How they voted in Congress`). Never repeat a breadcrumb or page title in an eyebrow or section heading.
3. **Buttons and links (spec + new).** Buttons state the action they perform (`docs/spec/design-spec.md` section 10: `Send invitations`, `Accept and join`, `Mark all as seen`). Links name their destination (`docs/spec/design-spec.md` section 2)—never `Click here`, `Learn more`, or vague verbs like `Type your address` when the link goes to `Find your legislators`. When a link opens an external government form rather than submitting inside Kestrel, say so in the label or adjacent note (keeping fixed spec labels such as `Send to my legislators` until changed by spec; see Proposed spec changes). On conversion pages for new visitors (`/for-organizations`), put `Create an account` first and `Sign in` second.
4. **Empty states (spec + new).** Follow `docs/spec/design-spec.md` section 10: say what is missing and give the concrete next step when one exists.
   - Use distinct copy for four cases: nothing recorded yet (`No actions are recorded yet.`), zero matches for search or filters (name the query or filter and link `Clear filters`), past the last page (`No more bills.` with a link back to page 1), and unsupported jurisdiction (`Kestrel does not cover that legislature yet.` with a link to a covered legislature).
   - Never instruct a read-only viewer or client guest to take an editor action; omit creation prompts when `canEdit` is false.
   - End every complete empty-state sentence with a period.
5. **Errors (spec + new).** Follow `docs/spec/design-spec.md` section 10: name the exact problem and how to fix it (`Check this address: bad-address.`). Never blame the reader, never expose raw error messages or stack traces, and never guess a cause you did not check. On 404 and fatal error screens, state what could not be found or loaded and offer a direct recovery action (`Go to Kestrel home` or `Try again`).
6. **Helper text (spec + new).** Follow "Say it once" (`docs/spec/design-spec.md` section 10). Add helper text only when it supplies a rule, constraint, time zone, privacy guarantee, or external-site warning the label cannot express (`Pacific time`, `We do not store your address.`, `Opens the Washington State Legislature's comment form.`). Never narrate controls visible immediately below (`Narrow the list by...`, `pick it in the filters below`) and never use spatial pointers (`The official title is above.`).
7. **Numbers, plurals, and dates (spec + new).**
   - Every count on a panel links to the bills or members behind it (`AGENTS.md` section 8), formatted with tabular figures (`docs/spec/design-spec.md` section 3).
   - Always pluralize grammatically (`1 bill`, `2 bills`, `1 seat`, `2 seats`); never hardcode plural nouns beside dynamic counts.
   - Use numerals for counts, vote thresholds, margins, and day windows (`20 bills`, `7 days`, `50 ayes`) so prose matches tables and legends.
   - Show legislative actions with the jurisdiction's legislative date (`AGENTS.md` section 5, rule 7). Name the time zone for scheduled jobs and as-of timestamps when relevant (`Pacific time`). Never print `"As of never"` when a check has not run; write `"The health check has not run yet."`.
   - Keep time windows consistent across linked pages: if a link promises 7 days of hearings, the target page must display 7 days.
8. **Legislative vocabulary (spec + new).**
   - Keep every fixed term from `AGENTS.md` sections 8–9 and `docs/spec/design-spec.md` section 10: `Aye` and `Nay`, `Broke with party`, `Changed sides`, `Not adopted` (amendment), `Failed` (motion), `New since you last looked`, `Client guest`.
   - Use standard legislative terms (`cutoff`, `substitute`, `engrossed`, `roll call`, `prime sponsor`, `executive session`) directly in workspaces and record tables. Standardize on `session cutoff` / `cutoff` rather than mixing `deadline` and `cutoff date`.
   - On public orientation pages (`Home`, `/civic`, `/find`, `/for-organizations`), briefly explain specialist terms the first time a resident could stumble—for example, `session cutoff (the deadline for a bill to clear a stage)` or `substitute bill (a committee's replacement text)`.
   - Do not use academic political-science jargon (`ideal point`) in public UI; use a plain label (`Voting alignment` or `Ideology score`) with a one-line explanation of the scale when shown.
   - Preserve proper capitalization of acronyms and official titles when building strings (`Former U.S. Senator`, never `Former u.s. senator`).
9. **"we" vs. "Kestrel" vs. neutral record voice (new).**
   - **Neutral record voice (default for all data panels, tables, and empty states):** Omit both `"we"` and `"Kestrel"`. Write `No official comment form is on file for Washington yet.` and `No bills are recorded as prime sponsor.`—not `We have no ... on file` or `... in our records`.
   - **"Kestrel" (product scope, attribution, and boundaries):** Use `Kestrel` when stating what the product covers, tracks, or does not do (`Kestrel tracks state legislatures and Congress.`, `Kestrel does not cover that legislature yet.`, `Kestrel does not send anything for you.`).
   - **"we" / "our" (privacy promises and operator policy):** Reserve first-person plural for commitments made by Click Platforms LLC where human accountability matters (`We do not store or log your address.`, `We keep only your state and district numbers in a cookie on this device.`).
10. **Roadmap and unbuilt features (new).**
    - Never present a deferred or unbuilt feature as live today. On `/for-organizations`, separate deferred post-pilot features (`passage odds`, `timing`, `vote predictions`) from live pilot features and label them plainly (`planned after the 2027 pilot`), or omit them until built.
    - Never expose internal release phases (`runs after the pilot`, `vote model`) on public civic pages. If a score or dataset is not yet computed, either omit the section or state plainly `Voting scores are not available for this session yet.`
    - When a future feature depends on a threshold, state the threshold without hardcoding a live state list that will go stale (`The national map appears once ten state legislatures are live.`).
11. **Page titles and meta descriptions (new).**
    - Every public route exports `metadata` or `generateMetadata` with both `title` and `description`.
    - The `<title>` matches the page's `<h1>` (for example, `/find` uses `Find your legislators`, not `Find your district`).
    - Dynamic detail and filtered index pages include the specific entity, chamber, or legislature in `<title>` (`HB 1427, ...`, `Appropriations, Washington House`, `Washington bills`).
    - Meta descriptions are one plain factual sentence under 155 characters stating what the page contains, with no promotional copy.

### Words to use and avoid

`docs/spec/design-spec.md` section 10 already bans `Yes`/`No`/`Yea`, `Defected`/`crossed over`, `Flip-flopped`, `Rejected`/`Killed`, `Unread`/`Fresh`, and `External user`. The table below adds terms found in current Kestrel copy.

| Avoid | Use instead | Why |
| --- | --- | --- |
| `from tables we compute ahead of time` | *(cut; state what the dashboard shows)* | Exposes internal precomputation architecture |
| `from one event per change` | `with no duplicate notices` | Internal data-model jargon (`core.bill_events`) instead of reader benefit |
| `built on our servers` / `made on Kestrel's worker server` | *(cut; say `delivered as PDF or Word` or `usually ready within two minutes`)* | Exposes deployment architecture that readers do not care about |
| `the vote model, which runs after the pilot` | `not available for this session yet` | Internal ML and release jargon on a public legislator profile |
| `Ideal point in this chamber` | `Voting alignment in this chamber` | Academic political-science jargon unfamiliar to residents and lobbyists |
| `We have no ... on file` / `in our records` | `No ... is on file yet.` / `No ... are recorded.` | Neutral record voice is shorter and matches the rest of the site |
| `deadline` / `Deadlines` (for legislative session dates) | `session cutoff` / `Session cutoffs` | Matches lobbyist vocabulary (`AGENTS.md` section 9) and `cutoff dates` on `/civic` |
| `No district maps have been drawn yet.` | `No district maps are loaded yet.` | `drawn` sounds like legislative redistricting rather than data availability |
| `Former u.s. senator` | `Former U.S. Senator` | Lowercasing the full role string corrupts `U.S.` and official titles |
| `Served from [date].` | `First took office [date].` (or `Served [start] to [end].`) | Reads like a date range cut off before the end date |
| `The official title is above.` | *(cut)* | Spatial filler that restates visible content (`docs/spec/design-spec.md` section 10) |
| `Not on this roll call` (for a legislator in the other chamber) | `Different chamber` | Implies a senator was absent from a House floor vote |
| `Type your address` (as link text) | `Find your legislators` | Link text should name where it goes (`docs/spec/design-spec.md` section 2) |
| `Every legislator` | `All legislators` | Keeps directory naming consistent across navigation and links |
| `As of never: the health check has not run yet` | `The health check has not run yet.` | Avoids broken `"As of never"` phrasing |

### Before and after

Every "Before" string below is taken verbatim from current site files. Fixed labels defined by `docs/spec/design-spec.md` (such as `Send to my legislators` and `Who is behind it`) are left intact here and listed under Proposed spec changes.

#### Marketing and audience copy

1. **`apps/web/app/(public)/for-organizations/page.tsx:44-46`**
   - Before: `A Kestrel workspace is where a lobby firm, advocacy group, or campaign tracks its bills together: who owns each bill, where the firm stands on it, what changed since anyone last looked, and which members to call before the next vote. The public site stays free; the workspace adds team workflow, speed, and reports.`
   - After: `A Kestrel workspace gives lobby firms, advocacy groups, and campaigns one place to track bills: who owns each bill, where your organization stands, what moved since you last looked, and which legislators to call before a vote. The public site stays free; workspaces add shared lists, alerts, dashboards, amendment drafting, and client reports.`
2. **`apps/web/app/(public)/for-organizations/page.tsx:11`**
   - Before: `Email and Slack alerts the moment a tracked bill moves, from one event per change.`
   - After: `Email and Slack alerts when a tracked bill moves, with no duplicate notices.`
3. **`apps/web/app/(public)/for-organizations/page.tsx:12`**
   - Before: `Where your bills stand by stage, committee, and deadline, from tables we compute ahead of time.`
   - After: `Where your bills stand by stage, committee, and session cutoff.`
4. **`apps/web/app/(public)/for-organizations/page.tsx:14`**
   - Before: `Scheduled reports for each client, built on our servers and sent as PDF or Word.`
   - After: `Scheduled client reports delivered as PDF or Word.`
5. **`apps/web/app/(public)/for-organizations/page.tsx:36`**
   - Before: `Clients and client guest access, client reports, amendment drafting, passage odds and timing, vote predictions, and the audit log.`
   - After: `Clients and client guest access, client reports, amendment drafting, and the audit log. Passage odds, timing, and vote predictions are planned after the 2027 pilot.`
6. **`apps/web/app/(public)/for-organizations/page.tsx:77`**
   - Before: `Sign in to create a workspace.`
   - After: `[Create an account](/sign-up) or [sign in](/sign-in) to start a workspace.`
7. **`apps/web/app/(public)/(home)/page.tsx:53`**
   - Before: `Kestrel follows ${plural(billCount, "bill")} in this session, every recorded vote, and the members who cast them.`
   - After: `Kestrel tracks [${plural(billCount, "bill")}](/bills?state=${HOME_STATE}) in this session, every recorded vote, and the legislators who cast them.`
8. **`apps/web/app/(public)/(home)/page.tsx:197-198`**
   - Before: `Lobby firms, advocacy groups, and campaigns use Kestrel workspaces to track bills together. See what a workspace adds.`
   - After: `Lobby firms, advocacy groups, and campaigns use Kestrel workspaces for shared bill lists, alerts, and client reports. [See Kestrel for organizations](/for-organizations).`

#### Empty states and errors

9. **`apps/web/app/(public)/civic/page.tsx:57`**
   - Before: `We do not cover that legislature.`
   - After: `Kestrel does not cover that legislature yet. [View civic tools for Washington](/civic).`
10. **`apps/web/app/(public)/bills/(index)/page.tsx:147`**
    - Before: `No bills match these filters. Clear a filter or widen the dates to see more.`
    - After: `No bills match these filters. [Clear filters](clearHref) or widen the date range.`
11. **`apps/web/app/(public)/bills/[state]/[session]/[id]/page.tsx:100`**
    - Before: `No plain-language summary yet. The official title is above.`
    - After: `No plain-language summary is on file yet.`
12. **`apps/web/app/(public)/dashboards/(index)/page.tsx:39`**
    - Before: `No district maps have been drawn yet.`
    - After: `No district maps are loaded yet.`
13. **`apps/web/app/(public)/people/[id]/page.tsx:199`**
    - Before: `Scores are not computed yet. They come from the vote model, which runs after the pilot.`
    - After: `Voting scores are not available for this session yet.`
14. **`apps/web/app/health/HealthTable.tsx:39`**
    - Before: `As of {report.asOf ? when(report.asOf) : "never: the health check has not run yet"}.`
    - After: `{report.asOf ? \`As of ${when(report.asOf)}.\` : "The health check has not run yet."}`

#### Helper text and public labels

15. **`apps/web/app/(public)/bills/(index)/page.tsx:128`**
    - Before: `Search by bill number, such as HB 1427, or by words in the title. Narrow the list by legislature, chamber, stage, subject, sponsor, or the date of the last action.`
    - After: `Search by bill number (such as HB 1427) or title words.`
16. **`apps/web/app/(public)/find/page.tsx:21-23`**
    - Before: `The Census Bureau's geocoder, a free public service, turns your address into a point on the map and names the districts around it. Kestrel then checks that point against the official Census district maps stored in our own database, for the maps in effect today.`
    - After: `The U.S. Census Bureau's free geocoder converts your address into coordinates, and Kestrel matches that point against current official Census district boundaries.`
17. **`apps/web/app/(public)/civic/page.tsx:79`**
    - Before: `[Type your address](/find) to find your legislators and how to reach them.`
    - After: `[Find your legislators](/find) by address to see their phone numbers, email, and office addresses.`
18. **`apps/web/app/(public)/dashboards/(index)/page.tsx:55-56`**
    - Before: `A national map comes once Kestrel follows at least ten state legislatures live. Today it follows Washington and Congress.`
    - After: `The national map appears once ten state legislatures are live.`
19. **`apps/web/app/(public)/bills/[state]/[session]/[id]/page.tsx:123`**
    - Before: `Type your address to see how your legislators voted` *(directly under `<h2>How your legislators voted</h2>`)*
    - After: `Enter your street address`
20. **`apps/web/app/(public)/bills/[state]/[session]/[id]/page.tsx:235`**
    - Before: `This bill is from the {key.session} session. The Legislature takes comments only on bills of the current session.`
    - After: `Comments are closed for the {key.session} session.`

#### Workspace copy

21. **`apps/web/app/w/[ws]/reports/page.tsx:72-73`**
    - Before: `Reports are made on Kestrel's worker server and are usually ready within two minutes. Files are kept for members of this workspace only, and for a client's guests when you share them.`
    - After: `Reports are usually ready within two minutes. Files stay private to this workspace, plus a client's guests when you share them.`
22. **`apps/web/app/w/[ws]/(home)/page.tsx:84-85`**
    - Before: `No bills tracked yet. Make a list in the left column, then paste bill numbers into it.`
    - After: `No bills are tracked yet. Select New list in the sidebar, then paste bill numbers to start tracking.` *(for viewers without edit access: `No bills are tracked in this workspace yet.`)*
23. **`apps/web/app/w/[ws]/reports/page.tsx:165`**
    - Before: `Lists (none picked means every tracked bill)`
    - After: `Lists (leave unchecked to include every tracked bill)`
24. **`apps/web/app/w/[ws]/reports/page.tsx:209`**
    - Before: `On demand. Scheduled reports are part of the Team and Firm plans.`
    - After: `On demand only. Upgrade to a Team or Firm plan to schedule recurring reports.`

### Proposed spec changes

**Proposals for the owner only.** None of these changes take effect until the owner approves them and updates `docs/spec/design-spec.md` (`AGENTS.md` section 2).

**Owner decision, 2026-11-23: all six approved.** Items 1, 2, 4, 5, and 6 are now in the design spec (sections 5 and 9) and the code. Item 3 is not applied: the guide was drafted against an older copy of the site, and decision 0055 had already renamed the directory link to "People", which no longer sits beside a near-identical label. For the same reason, some file and line references in "Before and after" point to older positions; the rules, not the line numbers, are what this decision sets.

1. **Bill comment button (`docs/spec/design-spec.md` section 9, line 237): change `"Send to my legislators"` to `"Open official comment form"`.**
   - Reason: The link opens an external government comment form; Kestrel does not send anything. The current label forces a defensive disclaimer directly beneath the button (`"Kestrel does not send anything for you."`), violating literal button naming (`docs/spec/design-spec.md` section 10).
2. **Bill sponsors aside (`docs/spec/design-spec.md` section 9, line 237): change `"Who is behind it"` to `"Sponsors"`.**
   - Reason: `"Who is behind it"` implies donors, PACs, or lobbying organizations, while the list holds official bill sponsors and already labels them `prime sponsor` and `cosponsors`.
3. **Public navigation (`docs/spec/design-spec.md` section 9, line 231): change `"Legislators"` to `"All legislators"`.**
   - Reason: `"Legislators"` sits right next to `"Your legislators"` in the header; `"All legislators"` distinguishes the full directory from the district lookup.
4. **Public header account action (`docs/spec/design-spec.md` section 9, line 231): show `"Workspace"` instead of `"Sign in"` when the reader is already signed in.**
   - Reason: A signed-in user who clicks `"Public site"` from a workspace currently has no header link back to `/w`.
5. **Vote margin phrasing (`docs/spec/design-spec.md` section 5, line 148): change `"57 to 40 ... 50 ayes were needed ... The motion cleared that line by 8."` to `"by 7"` (or `"7 votes above the 50 needed"`).**
   - Reason: 57 minus 50 is 7. Counting the threshold seat inclusively reads as an arithmetic error to reporters and lobbyists checking the tally.
6. **Hearing window across Home, Civic, and Hearings (`docs/spec/design-spec.md` sections 4 and 9): specify 7 days on Home and `/civic` to match `/hearings`.**
   - Reason: Section 4 sets `/hearings` to 7 days per page, while Home and `/civic` currently advertise 14 days and link into `/hearings`, hiding hearings 8 to 14 days out from page 1.

## Consequence

- Every person and coding agent writing or editing copy in `apps/web` follows this guide alongside `AGENTS.md` section 8 and `docs/spec/design-spec.md` section 10.
- Pull requests that add routes or change copy check every string against the rules above: reader benefit over architecture, grammatical plurals, neutral record voice for missing data, actionable empty states and errors, complete `metadata` (`title` and `description`), and honest marking of unbuilt features.
- The copy pass from `docs/reviews/2026-11-23-neon-copy-ux-review.md` will be applied against this guide. Non-spec copy fixes proceed directly under this decision; any item in **Proposed spec changes** waits until the owner approves it and updates `docs/spec/design-spec.md`.
