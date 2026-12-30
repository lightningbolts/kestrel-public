# 0052 Say-it-once and containers audit

## Context

Decision 0049 wrote two rules into the design spec: "Containers" in section 4 and "Say it once" in section 10. It did not apply them to every page. Task K-42 audits every `page.tsx`, `layout.tsx`, and shared component under `apps/web` against both rules. A line stays only when it adds a fact: a source, an as-of time, a count, a rule, or the next step.

One rule needs a reading. AGENTS.md section 8 says every panel shows its as-of time and its source. Design spec section 10 says nothing is said twice. When several panels on one view come from the same source, with the same read time, the source line now appears once, under the panel that holds the full record. A panel with a different source keeps its own line. The design spec outranks AGENTS.md (AGENTS.md section 2).

## Decision

### Shared styles

- `.pad`, `.empty`, and `.filters` are 20 px, and 16 px at 640 px and below. `.empty` was 24 px.
- `.view-switch` puts a view switch above its box, under the heading, with 12 px below it.
- `.map-controls` is a full-width flex row.
- `.record-stats` styles the whole-session sentence, which now shows only while a bill search narrows the filter counts.
- An empty state that stands in for a table or list is `empty box`, so the box keeps its place when there is no data.
- A count beside a heading is hidden at zero when an empty state below it already says "none".

### Lines removed and kept

| Page or component | Line | Removed or kept | Why, or the fact a kept line adds |
| --- | --- | --- | --- |
| Home | "Kestrel follows N bills in this session…" | Kept | Bill count and coverage |
| Home | "No bill actions were recorded in the last 7 days." | Kept | The window |
| Home | "All hearings in the next 14 days" | Kept | Next step and the window |
| Bills | Page meta "Search by bill number, such as HB 1427… Narrow the list by legislature, chamber, stage…" | Removed | Repeats the search placeholder and the filter labels |
| Bills | "No bills are loaded yet." | Kept | Says there is no data |
| Bill | "The official title is above." after "No plain-language summary yet." | Removed | Points at the title already on screen |
| Bill | Stage label in the "Where it stands" sentence | Removed | The stage bar right above it shows the same label |
| Bill | "No hearing is scheduled." in "Where it stands" | Removed | The "Public hearing" aside says it |
| Bill | "No public hearing is scheduled for this bill." | Shortened to "None scheduled." | The heading names the hearing and the bill |
| Bill | Source lines under "What it does" and "Where it stands" | Removed | Same source and time as the line under History |
| Bill | Source line under History | Kept | Source and as-of time |
| Bill | Address label "Type your address to see how your legislators voted" | Removed, default label "Your street address" | Repeats the heading "How your legislators voted" |
| Bill | "We send the address to the Census Bureau's geocoder…" | Kept | Where the address goes |
| Bill | "Opens the Legislature's own comment form… Kestrel does not send anything for you." | Kept | Where the button goes |
| Bill | "N actions" and "N recorded" beside History and Votes | Kept, hidden at zero | Count |
| Bill | Metadata description | Changed to the bill's description, its official title, or its stage and session | The old one repeated the page title |
| Vote | Source lines under the seat chart, "Broke with their party", "Changed sides", the full roll call, and other votes | Removed | Same roll call; the result panel keeps the one line |
| Vote | "No member voted against the majority of their party on this roll call." | Shortened to "None on this roll call." | The heading says what is counted |
| Vote | "All N members shown." | Removed | The All filter carries the count |
| Vote | "N of M members match "q"." | Kept | Count of a search |
| Vote | Committee name in "Housing: N of M members highlighted." | Removed | The picker beside it shows the committee |
| Vote record (person) | "N roll calls: N Aye, N Nay…" sentence | Removed | Each filter segment carries its own count |
| Legislators | "Showing Washington." | Removed | The heading's note names the legislature |
| Legislators | "To see another legislature, pick it in the filters below." | Kept | The next step |
| Legislators | "147 sitting members in 1 legislature." | Kept | Count |
| Person | "Senator, Sen., Senate" | "Sen." and "Rep." dropped after the role | The title only abbreviated the role; a leadership title still shows |
| Person | "No bills sponsored as prime sponsor in our records." | "No bills with this member as prime sponsor." | Plainer; still says what is missing |
| Person | Committees empty state | "None recorded." | The heading names committees |
| Person | Metadata description | "<Chamber>: roll call votes, bills sponsored, and committees." | Says what the page holds, not the title |
| Committee | "No members are recorded for this committee." | "No members are recorded." | The page is the committee |
| Committee | Chamber and session beside "Members in the chamber" | Removed | The eyebrow names the chamber, and the Members note names the session |
| Committee | "N of 98 members sit on this committee; the rest are faded, and the chair is ringed." | Kept | Count and how to read the chart |
| Hearings | "No hearings are scheduled this week." | "No hearings are scheduled. Try the next week." with a link | Adds the next step; the date range is in the heading |
| Your legislators | Eyebrow "Your legislators" | Removed | Repeats the title |
| Your legislators | "N roll calls" beside each grid | "Floor roll calls, newest first" | The pager carries the count; the note says what and in what order |
| For organizations | "The public site stays free; the workspace adds team workflow, speed, and reports." | Removed | Restates the plan table below |
| Civic tools | "The cutoff dates for this session are not entered yet." | Kept, as `empty box` | Says there is no data |
| Dashboards | "Every number links to the bills behind it." | Removed | Every number is a link; the footer says each panel names its source |
| Dashboards | "Counts from the bills, members, and roll calls Kestrel stores." | Kept | What the counts are from |
| Dashboard panels | Topics note "Bills this session, by topic" | Removed | The heading and the session switch say it |
| Dashboard panels | "this session" in the sponsors, committees, and unity notes | Removed | The session switch says it |
| Dashboard panels | "Each number links to the bills voted on." | Removed | Every number is a link |
| Dashboard panels | Unity rule ("A tie within the party counts as no majority.") | Kept | The rule |
| Dashboard figure | Eyebrow that repeated the panel title | Chamber and session | The last crumb is the panel title |
| Dashboard figure | "There is nothing behind this number: the count is zero." | "Nothing to list. Back to the dashboard." | Adds the next step |
| Chart figure | Visible figcaption | Screen readers only | The heading and the panel note say it |
| Side panel (bill) | Stage label sentence and "No actions are recorded yet." above History | Removed | The stage bar and the History empty state say them |
| Side panel (person, committee) | Empty states | "None recorded.", "None as prime sponsor.", "No members are recorded." | The heading names what is missing |
| Workspace bill | "N actions" beside Timeline, "N versions" beside Versions | Removed | The tab labels carry the counts |
| Workspace bill | Version pair note beside "What changed" | Removed | The version pickers show the pair |
| Workspace bill | Source lines under History and Versions | Removed | Same source as the Timeline's line, which stays |
| Workspace vote | Same removals as the public vote page | Removed | Same reasons |
| Workspace chamber | Committee name in the highlight note | Removed | The picker shows it |
| Workspace insights | "in the next 7 days" in the agenda empty state | Removed | The heading names the window |
| Workspace reports | Count beside the heading at zero | Hidden at zero | The empty state says it |
| Workspace settings | Pending and client counts at zero | Hidden at zero | The empty states say it |
| Workspace settings | "A client folder groups the bills you track for one client." | Kept | What a client folder is |
| Account (sign-in and sign-up) | "the same account works on both" | Removed | "Kestrel accounts are Click accounts" says it; "or make one here" stays as the next step on the sign-up page |
| Plan notes (drafts, insights, alerts, Slack) | "… is part of the Team and Firm plans." | Kept | The rule |

### Containers

| Page or component | Change |
| --- | --- |
| Public vote, workspace vote, workspace chamber | The seat view switch moved out of the box to `.view-switch` above it |
| Workspace home, lists | The view switch moved from the page actions to `.view-switch` above the content |
| District map | The switches moved out of the heading to `.view-switch`; the map is `box pad` |
| Legislators | The filter form is `box filters`; the House and Senate switch sits above the chart box |
| Committee | "Members in the chamber" was a section inside the Members section; it is now a sibling section |
| Dashboard chart, Timeline | The figure is one `box pad` |
| Makeup panel | Each chamber's bar, table, and note share one `box pad` |
| Health table, workspace home, workspace people | Each table is in `box scroll-x` |
| Workspace people | The followed list is an `aside` with its own heading |
| Voice vote panel, drafts note, insights note, alerts and Slack plan notes | A box that held only text lost its box |
| Drafts rebase form | No longer a box inside the draft's box |
| Vote empty states | Moved out of the table's box to `empty box` |

### Guard test

`apps/web/test/say-it-once.test.ts` scans every `.tsx` file under `app` and `components` and fails on:

- a filler phrase ("Here you can", "Below is a list", "This section shows", "Use this page to", "Welcome to", "simply", "easily") outside a comment;
- a string `className` holding both `box` and `note`, which is a box only for text;
- an element with the class `box` written inside another such element in the same file.

The nesting check reads the Prettier layout: a closing tag sits at the indent of its opening tag. It cannot see a box that a child component renders inside a parent's box. The browser check covers that case.

## Consequence

- Each view shows its source once when its panels share one source. A new panel from a different source adds its own line.
- An empty table keeps its box, so a page with no data has the same layout as one with data.
- A new caption must add a fact, or the guard test and review will catch it.
