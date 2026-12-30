# Kestrel UI/UX audit, December 6, 2026

Scope: the live public site at kestrel.joinclick.co, checked page by page against `docs/spec/design-spec.md`. It was tested at 800 px desktop width in dark mode and at 375 px phone width in light mode. On every page a script checked for missing labels, broken heading order, horizontal overflow, text under 12 px, middle dots, all-caps labels, mock data, and stray `NaN`/`undefined`. I also tried the address lookup, the search dialog, and the 404 and 401 paths.

The workspace app (`/w/click-platforms`, Firm plan, owner role) was checked separately in the owner's own signed-in Chrome at 1456 px, read-only: nothing was created, edited, or saved. See "Workspace app" below (findings W1 to W24).

Not covered: the account, invite and unsubscribe pages, and the workspace at phone width (the window resize didn't apply in that Chrome session).

Pages visited: `/`, `/bills`, `/bills?state=wa`, a bill page (`/bills/wa/2025-2026/hb-1960`) and its `/text` page, `/votes`, a vote page, a person page, `/reps` (empty and after lookup), `/find`, `/people`, `/hearings`, `/executive-orders`, `/dashboards`, `/dashboards/wa`, `/civic`, `/for-organizations`, `/law`, `/law/wa`, `/compare`, `/sign-in`, an unknown URL, a missing bill, `/w`.

## What works well

- The frame is consistent. Every page has the sticky header, Back pill, breadcrumbs, serif title, section heads with source lines, and the four-column footer.
- Basic accessibility is clean. On every page: no images without alt text, no unlabeled inputs, no duplicate ids, no skipped heading levels, no horizontal overflow at 375 px, no mock or `NaN` text.
- The vote displays are strong. Seat arcs have keyboard help, there are party tables, a "50 ayes were needed… cleared that line by 46" sentence, "Broke with party" filters, and a full roll call with search.
- The bill text page works well: a version timeline in a sticky aside, word-count diffs per version, and "Compare with".
- The address lookup works end to end. Suggestions appear as you type, the lookup returns the right district, and it shows state members and Congress.
- The search dialog is fast and grouped, with key hints in the footer.
- The missing-record 404 (for example a bill that doesn't exist) is styled, helpful, and returns HTTP 404.

## Findings

Severity: **P1** breaks a task or misleads; **P2** a clear usability or spec problem; **P3** polish.

### P1: fix first

| # | Page | Problem | Fix |
| --- | --- | --- | --- |
| 1 | Any unknown public URL (`/this-page-does-not-exist`), `/w` signed out | Returns **HTTP 401 "Sign in to continue"** instead of 404. The page has no header, no footer, and a fallback font, so it looks like a different site. A typo'd link tells a member of the public to sign in. The footer's "Your workspaces" link lands here too. | Send unmatched public paths to the styled 404. For `/w/*`, redirect to `/sign-in?redirect_url=…` instead of showing a bare 401 page. |
| 2 | `/votes` (desktop) | **Overlapping text**: on appointment rows, "Appointment SGA 9171" runs into the Motion column ("SGA 917**The** Appointment be Confirmed"). The Result cell is also blank on those rows. | Let the bill cell wrap (or drop the "Appointment" prefix) and fill Result for confirmations ("Confirmed"). |
| 3 | `/` vs `/bills` vs `/law` | **Bill totals disagree.** The home hero says "232,329 bills in 53 legislatures", while `/bills` and `/law` say "501,351 bills". Nothing says the first is current sessions only. | Label the hero ("232,329 bills this session…"), or use the same number everywhere. |
| 4 | `/bills` default, `/bills?state=wa`, `/votes`, `/reps` | **Low-value records lead the lists.** The national bill list opens on Puerto Rico bills with 600-character Spanish titles. Washington's list and the vote list open on gubernatorial appointments (SGA) with ALL-CAPS names, "Deceased."/"Resigned." as the last action, and a "Track this bill" button. A senator's "Recent votes" on `/reps` are three appointment confirmations. | Leave appointments out of bill lists and recent-vote snippets by default, behind a "Type" filter. Clamp titles to 2 lines with the full title on hover or on the bill page. |
| 5 | `/hearings`, home "Hearings you can speak at" | Congress **floor sessions are listed as hearings** at "12:00 AM EST", which looks like a placeholder for an unknown time. One floor session lists dozens of post-office renaming bills, each tagged "Other". The page is 22,773 px tall for 7 days. | Leave floor sessions out of "hearings you can speak at", or label them. Show "Time not set" instead of midnight. Fold agendas longer than 5 bills ("Show all 37 bills"). |

### P2: usability and spec gaps

| # | Page | Problem | Fix |
| --- | --- | --- | --- |
| 6 | `/law` | Breaks two "Patterns we avoid" (spec §2): **small all-caps labels** ("LEGISLATION", "EXECUTIVE ACTION", "COMMITTEES", "CODIFIED LAW") and **stat tiles in bordered cards**. `/law/wa` treemap labels are also all caps and cut off ("LIE…", "PER…", "WEE…"). | Rebuild `/law` as a ruled list with up to three figures per row, no boxes, sentence case. Hide treemap labels below a minimum block size and rely on hover or the Outline view. |
| 7 | `/law` | The Law hub is **not in the header nav or Menu**. It is only in the footer, as "State law", while the page calls itself "Law" and the breadcrumb on `/law/wa` says "State law". | Add it to the Menu, and pick one name. |
| 8 | Bill page | **The fiscal note section is huge**: every agency note of every fiscal package is fully expanded, in a bordered box (spec §4 allows a box only around bill text). Year headers wrap ("2025-<br>27"). Copy uses middle dots ("Published Mar 26, 2026 · Open OFM package PDF") and em dashes. It shows an internal failure: "Not parsed — could not read this note reliably." The page is 10,641 px on desktop and 15,046 px on a phone. | Show the newest package's totals first and fold each agency and each older package. Drop the box. Replace the middle dot with a comma. Reword the failure as "This agency's note is available as a PDF." |
| 9 | Bill page | **"How to weigh in" on an enacted bill** says "No hearing scheduled." and offers an embed box. | Once a bill is enacted, failed, or dead, say so ("This bill became law on Apr 1, 2026; Chapter 260, 2026 Laws") and hide the weigh-in actions. |
| 10 | Bill page | **"What it does" shows the raw enacting clause** ("AN ACT Relating to…;", ending in a semicolon) when there is no summary. | Use the short description already in the lede, or hide the section when it would only repeat the title. |
| 11 | Bill page, Hearings table | The **"Status" column is empty** on every row. "Committee vote" / "Public hearing" sit under "On the agenda". | Drop the column, or fill it ("Held", "Canceled"), and rename the other column "Type". |
| 12 | Bill page, Votes | Each roll call repeats the full seat arc, the paragraph "Hover over a seat to see who holds it; click to open their page. Keyboard: Tab to the chart…", and an orphan fragment after a link ("Chamber view / shows every seat, who broke with their party, and the full roll call."). | Show the arc on the first vote only and a bar for the rest. Put the keyboard hint behind a "?" or in screen-reader text. Make the link say "Open the full vote". |
| 13 | Vote page | The **title is the generic motion** ("Final Passage as Amended by the Senate"). The bill's name, "Defective license plates", is a small line under it, so every final-passage vote has the same H1. | Lead with the bill ("HB 2114, Defective license plates") and put the motion in the lede, or make the motion a subtitle. |
| 14 | Vote page, People | Seat-arc caption "50 for a majority" renders at **7.5 px** (SVG text scaled down). | Draw the caption in HTML outside the SVG at `--text-small`. |
| 15 | Vote page | The tally says "Not voting 2" while the roll call says "Excused" for the same members. | Use one term, or show "Not voting (Excused)". |
| 16 | `/reps` result | **Congress is buried.** After the three state cards comes a long "How they voted this session" table, full of "Different chamber" cells, before "In Congress". The page promises "state legislature and Congress". | Put all six members (state and federal) in the cards first, then the vote tables. Show "—" or collapse non-matching chamber cells instead of repeating "Different chamber". |
| 17 | `/reps`, `/find`, home, bill page | **The privacy paragraph repeats under every address field**: about 50 words before "Use my location", on four pages. `/reps` and `/find` are two pages for the same task, with different titles ("Your legislators" vs "Find your legislators"). | Shorten it to one line plus a "How we handle your address" link. Merge `/find` into `/reps` with a redirect. |
| 18 | `/people`, `/votes`, `/civic` | **Pages quietly default to Washington** for a national site. `/people` opens with a big Washington House seat arc above the national directory. `/votes` shows "Washington State Legislature, Floor votes". `/civic` shows Washington's tools and "Deadlines, 2027-2028 Regular Session", while every other page says 2025-2026. | Default to the visitor's state from the district cookie, or ask them to pick one. On `/people`, put the directory first. Fix the session label on the civic deadlines. |
| 19 | `/compare` | **Dead end**: it says to pick 2 to 6 bills, but there is no picker. The only path is to go back to the bills list. | Add a bill search box ("Add a bill") on the page. |
| 20 | `/for-organizations` | **No way to act on a plan.** There is no button per plan, only the line "Sign in to create a workspace." at the bottom. Prices mix per month ($25/mo) and per year ($1,500/yr, $5,000/yr), so they are hard to compare. | Add a "Start with Advocate / Team / Firm" button to each plan. Show both monthly and yearly prices, or yearly for all three. Add a contact link for firms. |
| 21 | `/sign-in` | The page has no site header, so the only way back is the browser. The copy spends three paragraphs explaining "Click accounts" and why Google says "continue to Click". | Keep the header (or a Back link), cut the copy to one line ("Kestrel uses your Click Platforms account"), and move the rest to a help link. |
| 22 | Home | The redesign spec (§1) calls for a white band with the latest notable floor vote and its seat arc, and "This week" figures. The live home has neither. "Recent floor votes across legislatures" shows six votes, all from Congress, with "Showing 6 of 335,974 floor votes." The as-of line spans five days ("Dec 1… to Dec 6…"). | Build the featured-vote band from the spec and mix legislatures in the vote list. Replace the "6 of 335,974" line with "See floor votes by legislature". |
| 23 | `/bills`, `/hearings`, `/executive-orders` | Date filters are **plain text fields with a "YYYY-MM-DD" placeholder**. | Use `type="date"` (themed through `color-scheme`, as the spec says). |
| 24 | `/dashboards` | The page is 22,554 px tall. The map first shows "Loading map." and needs ⌘+scroll to zoom. The "Every legislature" table has 12 columns, which is too wide to read at 800 px. | Fold the table to the 5 key columns with a "More columns" switch. Give the map a fixed-size skeleton so "Loading map." doesn't sit on an empty area. |
| 25 | `/dashboards/wa` | Copy exposes internal gaps: "Trifecta status is not shown: Kestrel does not load the governor yet." In the interim, "Trend" shows a column of twenty zeros. Session naming is inconsistent ("2025-2026 Regular Session" vs "2023-2024 Biennium"). | Hide the trifecta line until the data exists. Hide the "Acted on this week" column when every value is 0. Use one naming pattern for sessions. |

### P3: polish

| # | Page | Problem | Fix |
| --- | --- | --- | --- |
| 26 | Home tile map | Screen-reader labels say "Maine: 1 bills with an action…". | Make it singular when the count is 1. |
| 27 | Home tile map, phone | At 375 px the tile map wraps into a 7-wide grid that no longer looks like the U.S. | Keep the geographic grid and scale the tiles down, or switch to a ranked list on phones. |
| 28 | `/bills` filters | The second date field ("to") has an empty `<label>`. | Give it a hidden label, "Last action to". |
| 29 | Person page | Bill titles mix short titles (2025-26) with full long titles (2023-24). The pager shows "Latest bills" on page 1, where it does nothing. | Clamp titles to 2 lines. Hide "Latest bills" on the first page. |
| 30 | `/votes` (phone) | Rows render as bordered cards while every other list is ruled. The bill label sits on its own line for bills but inline for appointments. | Use the ruled stacked layout from `/bills`. |
| 31 | Bills list (phone) | Each row is about 140 px tall because of the full-size "Track this bill" button, so only about 5 bills fit per screen. | Use the small (36/44 px) ghost button, or a bookmark icon with a label, on phone rows. |
| 32 | Search dialog | "climate" ranks "SB 5474 Organic, etc. agriculture" first, with no visible match, and shows an empty "Votes" group heading. Pressing `/` from the page didn't open the dialog in my test; the Search pill did. | Rank by title match and recency. Hide empty groups. Check the `/` shortcut when focus is on `<body>`. |
| 33 | Civic tools | "Link checked Nov 20, 2026." repeats under each of the three voting links. | Say it once for the group. |
| 34 | Home | The console logs a 401 on every anonymous page load (a session probe). | Have the session probe return 200 with `{signedIn:false}` so real errors stand out. |
| 35 | Many pages | The same as-of line repeats on every section with identical text (for example the bill page's "As of Nov 26, 2026, 12:50 PM PST, from Open States." five times). | Spec §4 keeps the source line, but when consecutive sections share a source, show it once in the page head. This needs a spec decision. |

## Suggested order

1. Routing and correctness: #1 (401 for unknown URLs), #2 (overlap), #3 (bill totals).
2. List quality, which shapes the first impression on the three busiest pages: #4, #5.
3. Bill page diet, the most-used page, now 10–15k px: #8, #9, #10, #11, #12.
4. Spec violations on `/law`: #6, #7.
5. National defaults and resident flow: #16, #17, #18.
6. Conversion: #20, #21, #19.
7. Then the P3 list.

For the workspace (paying customers, so arguably ahead of the public P2s):

1. Trust in client data: W1 (client page shows 0 bills), W2 (whose position).
2. Broken interactions: W3 (sponsor click opens the bill), W4 (wrong cutoffs), W5 (column drift), W8 (scroll jump), W11 (axis collisions).
3. Feed and copy quality: W6, W20, W16, W19.
4. Then the rest of the W-P2 list.

## Workspace app

Pages visited: `/w` (picker), workspace home in all four views (Activity, Table, Board, Timeline), Dashboard (`/insights`), a workspace bill page (HB 391 and H.R. 185), a client page, Amendment drafts and one draft, Reports, Lobbying log, Client conflicts, Followed legislators, Recently viewed, Members and settings, Your alerts, the notification bell. The same script ran on each page; every one came back clean on labels, heading order, overflow, mock data, and all-caps labels. There were no console errors.

### What works well

- The sidebar is clear and stable: clients, lists, legislators, tools, each with counts.
- Yellow is used correctly. It appears only on Followed legislators ("90 new actions since you last looked", bill numbers ringed, a yellow dot on the sidebar item), with a "Mark all as seen" button.
- The Dashboard's "Needs attention" list is the right idea: five plain rows with counts that link to the bills.
- The Board view has a useful "No bills in: Introduced, In committee…" line instead of empty columns.
- The Client conflicts page explains the rule in one paragraph and has a clear empty state.
- The Recently viewed page's filters (Yours, Team, All; Changed since your last view) fit a team workflow well.

### W-P1: fix first

| # | Page | Problem | Fix |
| --- | --- | --- | --- |
| W1 | Client page (Test client A) | It says **"0 bills. No bills for this client yet."** But Test client A has a Support position on HB 391 and an amendment draft on HB 4703. The sidebar count is also 0. A client is only its lists, so work done for a client doesn't show on its page. | Count a bill as the client's when the client has a position, a draft, or a list containing it. At minimum, show "Positions for this client" and "Drafts for this client" on the page. |
| W2 | Dashboard vs Table | **Positions conflict, with no label saying whose.** The Dashboard ("All clients") lists HB 391 under bills "you support". The Table and the bill page show the workspace's position as "Oppose unless amended". The Support belongs to Test client A, but the Dashboard doesn't say so. | Name the owner on every position outside the bill page ("Support, for Test client A"). In "All clients" mode, either group by client or show only the workspace's own positions. |
| W3 | Table view | **Clicking a sponsor's name opens the bill**, not the person's side panel. The row's click handler wins over the name link. This breaks spec §4 ("Any person or committee name opens it"). | Stop the row's click from firing when the click target is a link inside the row. |
| W4 | Timeline view | **The session-cutoff lines are Washington's** (Policy Committee Cutoff, House of Origin Cutoff…, 2025 and 2026), but the tracked bills are from Congress, Michigan, Ohio, New Jersey, and Washington. The dashed lines suggest deadlines that don't apply to most rows. | Draw cutoffs per row's legislature (a tick on that row only), or only when every shown bill is from one legislature. List them under the legislature's name. |
| W5 | Activity view | **Columns don't line up across days.** Each day is its own table, so the Title column starts at a different x on each day (747 px under Saturday, 704 px under Friday). The header row also repeats under every day. | Use one table with day rows as full-width group headers, or fixed column widths. |

### W-P2: usability and spec gaps

| # | Page | Problem | Fix |
| --- | --- | --- | --- |
| W6 | Activity view | **The feed is noisy and has wording bugs**: "Moved to to the president" (doubled "to"), "An action was withdrawn from the record" three times in a row for H.R. 185, two "New version of the text" rows for the same bill (one undated). Events detected on Dec 5 sit under "Saturday, Dec 5" with an action date of Dec 4 beside them, so it's unclear which date the grouping uses. Michigan titles run to 300 characters. | Fix the "to to" copy. Collapse repeats ("3 actions withdrawn"). Group by action date, or label the heading "Seen Saturday, Dec 5". Clamp titles to 2 lines. |
| W7 | Workspace home | **There is no "new since your last visit" bar**, which spec §1 lists first for the workspace. "Pick up where you left off" sits at the top instead, and in all four views it pushes the bill list below the fold. | Add the bar when there's new activity. Make Pick up a single row of three, or fold it. |
| W8 | View switch (Activity, Table, Board, Timeline) | **Switching views jumps the scroll** to the top of the page (from about 470 px to 200 px), not to the panel. Spec §2 says to redraw only the panel and keep the scroll position. | Swap the panel client-side and keep `scrollY`, or scroll to the view switch. |
| W9 | Table view | **The columns are cramped at 1456 px**: Title, Sponsor, and Last action wrap to 3–5 lines while the position menu and an empty Client column take space. The party suffix breaks across lines ("Jack Daniels R-" / "32"). | Hide the Client column when no bill has a client. Give the position menu a fixed narrower width. Keep the name and suffix together (`white-space: nowrap` on the suffix). |
| W10 | Board view | **Card titles are cut to about 15 characters** ("Require tax rate a…", "Prohibit diversity, equity, an…"), so the cards say little beyond the bill number. | Let titles wrap to 2 lines and put the position under the title. |
| W11 | Timeline view, workspace bill page timeline | **Axis labels collide** ("Apr 2025Jul", "Jan 2026Apr"). The year marker "2024" sits over "Jan 2025". The "Today" flag covers "Oct". On the bill page, stage labels stack at the right edge, and a "22" bubble sits at the start of the House row with no key. The zoom buttons are literal "-" and "+". | Skip tick labels that would overlap. Put the year on its own line. Offset the Today flag. Explain the count bubble ("22 actions") in the legend. Use real minus and plus signs with labels ("Zoom out", "Zoom in"). |
| W12 | Dashboard | **Metadata repeats twice on every panel**: an "As of … from 5 sources / View all 5 sources" line and an "Updated Dec 6, 2026, 8:13 PM PST" line, six or more times. **Time zones are mixed** on one page: most panels say 8:13 PM PST, and Recorded votes says 11:13 PM EST for the same update. | Show "Updated" once in the page head and keep only the source line per panel. Show every time in the reader's (or workspace's) time zone. |
| W13 | Dashboard | "Allies and opponents" says "No source is recorded yet." That's internal wording. The district map's region menu opens on "Alaska, U.S. House" and lists every state, not the 5 the workspace tracks. | Say "No organizations have signed in on these bills yet." and drop the source line. Open the map on the workspace's busiest legislature and list the tracked ones first. |
| W14 | Workspace bill page | "What it does" for HB 391 is the full Ohio "To amend sections 133.18, 306.32, … 5748.08 of the Revised Code…" paragraph, about 60 section numbers before the purpose. The vote table has a "Not matched" party row (1 member: Rep. Caleb Stidham), which exposes a data gap. | Show the purpose clause first and fold the section list ("Amends 54 sections of the Ohio Revised Code"). Show unmatched members under their known party, or as "Party not on file". |
| W15 | Workspace bill page | Under "Related bills", HB 443 (*Prohibit enforcing property tax liens against certain homesteads*) is shown as **"100% shared text"** with HB 391 (*tax rate on ballots*). These look like different policies. | Check the matcher: 100% on different subjects is probably shared boilerplate. Exclude boilerplate sections, or cap the label at "High overlap". |
| W16 | Amendment draft | **"Who could offer it" lists House members** (Jamie Raskin, Victoria Spartz) for H.R. 9600, which is "Referred in Senate". At that stage only senators can offer the amendment. The three-column layout leaves the bill-text editor about 280 px wide at 1456 px. "Amends Referred in Senate" reads oddly. | List members of the chamber where the bill now sits. Let the editor and redline share the width, with the aside folded under a toggle. Write "Amends the Referred in Senate version". |
| W17 | Amendment drafts list | There is no "New draft" button or line saying how to start one. Drafts start only from a bill page. | Add "Start a draft from a bill" with a bill picker, or a line saying where to start. |
| W18 | Reports | "Delete" sits next to "Run now" with the same pill style. The Word file is a link with no "Download", while PDFs have one. The intro and the Word export (on draft pages) mention "Kestrel's worker server". | Make Delete a quiet text button, set apart and asking for confirmation. Use one "Download" pattern. Drop the server wording ("Reports are usually ready within two minutes"). |
| W19 | Lobbying log | The page says "You file this report with the Public Disclosure Commission" (Washington's PDC) for a workspace whose bills are mostly federal, Michigan, Ohio, and New Jersey. It suggests "You set a position" as lobbying activity to log, but setting a position in Kestrel isn't a lobbying contact. | Name the filing body per lobbyist's registration state, or say "your state's disclosure office". Suggest only contacts, meetings, and testimony, not internal position changes. |
| W20 | Followed legislators | Feed copy is garbled: "Aye on Passed, passed", "Aye on On the Cloture Motion S.Res. 979, passed". Co-sponsors of the same bill appear as separate full items with the full long title repeated (H.R. 11224 twice). There is no filter by legislator for 90 new items. | Build the line as "Voted Aye on the cloture motion, S.Res. 979 (passed)". Merge same-bill items ("Raskin and McGovern introduced H.R. 11224"). Add a legislator filter. |
| W21 | Your alerts | The "Test" list shows "Alert off" while its activity boxes below are checked, which reads as on. Each of the 10 legislators has its own form and its own "Save alert settings" button (11 save buttons on one page). | Grey out or fold the activity options when the alert is off. Use one Save for the page, or save on change with a toast. |
| W22 | Members and settings | The first tab, "Members and settings", repeats the H1. One long page holds members, invitations, domain join, clients, and billing. Billing says "Firm plan / Firm plan / No subscription. Kestrel set this plan." The closing note says to switch workspaces "from the menu at the top of the left column", but the sidebar header shows no menu. Remove buttons sit right beside the role menus. | Rename the tab "Members". Move Clients and Billing to their own tabs. Say the plan once. Fix the switcher note, or add the switcher. Separate Remove from the role menu. |
| W23 | Workspace picker (`/w`) | There is a "New workspace" button and also a full "Create a workspace" form on the same short page. The workspace card is a bordered box. | Keep one: the button opens the form. Show workspaces as a ruled list. |
| W24 | Notification bell | Items show only the bill number and an event type ("HB 843 Vote recorded"), with no title, no unread marker, and no "Mark all as read" or "See all" link. | Add the short title, an unread mark (yellow ring, per the spec), and a footer link to the full feed. |

## Next pass

- The workspace at 375 px.
- The account, invite and unsubscribe pages.
- A keyboard-only walk of the seat chart, menus, and side panel.
- Light-mode contrast on the dashboards and the tile map scale (dark mode was the main pass here).
