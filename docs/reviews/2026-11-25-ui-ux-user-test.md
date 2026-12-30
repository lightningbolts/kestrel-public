# UI and UX user test, 2026-11-25

Tester: Claude (Opus 5.5), acting as a Washington lobbyist, in Chrome against the live site
https://kestrel.joinclick.co, signed in as the owner of the `click-platforms` workspace (Free plan).
Gemini "Neon" reviewed this list afterward; its findings are marked **(Neon)**.

Scope: home, legislature dashboards and the national map, bills, people, search, address search,
hearings, civic tools, executive orders, and the workspace (home, lists, dashboard, settings).
Checked at desktop width (1444 px), at 570 px (the narrowest Chrome window), in light and dark
themes, and with the console open. No console errors were logged on any page.

Severity: **High** means a lobbyist gets wrong information or an empty page where data exists.
**Medium** means a control or label that does not match what it does or what the data says.
**Low** means polish.

Status: **Fixed in PR_X** (pull request), **Data** (the panel is empty because a job or load has not
run; listed with what fills it), **No change** (the spec asks for what the page does), or **Open**
(not fixed here, with the reason). Neon's citation corrections are applied in place.

Spec references: "DS" is `docs/spec/design-spec.md`, "AG" is `AGENTS.md`.

## Findings

### People and committees

**F-01. Every member shows "None recorded" for committees. High.**
- Where: `/people`, `/people/<id>` (for example Peter Abbarno), `/reps`, the member card on vote pages.
- Did: opened the directory and several member pages for Washington, Congress, and other states.
- Saw: the Committees column and panel say "None recorded" / "No committee seats are recorded." for
  every member. The Committee type seat chart on the same page shows 97 of 98 Washington House
  members with seats, so the data is there.
- Cause: `committeesFor` in `apps/web/lib/data/people.ts` keeps only seats whose session
  `start_date` equals the member's newest session `start_date`. The Washington adapter and the
  Open States backfill create sessions without a `start_date`, and `null = null` is never true,
  so no row comes back.
- Should: list each member's current committee seats with chair and vice chair roles (DS sections 3
  and 9; citation corrected by Neon).
- Status: Fixed in [#131](https://github.com/lightningbolts/kestrel/pull/131). Seats come from the member's newest session, ordered by start date with
  the session identifier as the tiebreak, so undated sessions still match.

**F-02. The Washington Senate shows 51 seats in a 49-seat chamber. High.**
- Where: `/people?leg=wa` makeup chart, `/dashboards/wa` ("Democrats 32, All members 51").
- Saw: Sen. V. Hunt (D-5) and Sen. E. Alvarado (D-34) each appear twice.
- Cause: two open `core.person_roles` rows for the same person and chamber. `chamberMakeup` and the
  dashboard seat count count rows, not people.
- Should: one seat per sitting member; the chart totals must match the chamber's seat count
  (DS sections 5 and 6, "One dot per seat").
- Status: Fixed in [#145](https://github.com/lightningbolts/kestrel/pull/145) (K-89): the roster keeps one person per member.

**F-03. The person page Scores panel is empty while party unity data exists. Medium.**
- Where: `/people/01a20161-5b28-7b78-9856-13c65defcfad`.
- Saw: "Scores are not computed yet... after the pilot", while the same page shows "Broke with
  party 58".
- Should: a panel with nothing to show is left out (DS section 10, "Say it once"; Neon C-3).
- Status: Fixed in [#132](https://github.com/lightningbolts/kestrel/pull/132). The Scores section is left out when no scores are stored.

**F-04. Members of legislatures whose bills are not loaded show "0 bills sponsored" as a link. Medium.**
- Where: `/people` for New Jersey and others. New Jersey has 11,504 bills, yet its members show 0.
- Should: a count that is not computed says so instead of 0 (AG section 8: every number links to
  the bills behind it; a zero that is not real misleads). CA and IL sponsor rows are still loading,
  so partial counts there are expected.
- Status: Fixed in [#153](https://github.com/lightningbolts/kestrel/pull/153). A legislature whose newest session has no sponsor row naming a member shows "Sponsors not loaded" (Neon's words, decision 0115). The sponsor link pass runs with the hourly Open States live runs once K-03 finishes.

**F-05. Chamber filter labels mix generic and named chambers. Low.**
- Where: `/people` filters: "Lower chamber" next to "Senate".
- Should: one naming style (DS section 10, plain words).
- Status: Fixed in [#139](https://github.com/lightningbolts/kestrel/pull/139). Filters and headings use each chamber's own name (decision 0124).

**F-06. The makeup chart has no Party unity color mode. Medium.**
- Where: `/people` makeup chart.
- Should: Party, Committee type, Tenure, and Party unity (DS section 6).
- Status: No change. Decision 0048 leaves Party unity off the public makeup chart until a
  precomputed per-member source exists (Neon).

**F-07. Changing the makeup color mode reloads the whole page. Low.**
- Where: `/people#makeup`.
- Should: switch in place, keeping scroll position (DS sections 2, 4, and 10; citation corrected by
  Neon).
- Status: Fixed in [#156](https://github.com/lightningbolts/kestrel/pull/156). The makeup chart switches its color on the page, with no request, and keeps the scroll position; the address and every link keep the choice.

### Your legislators (`/reps`)

**F-08. The roll-call grid says "No record" where the member sits in the other chamber. Medium.**
- Saw: a House member's cell on a Senate-only roll call reads "No record"; the bill page says
  "Different chamber" for the same case.
- Should: "Different chamber", the same words on both pages (DS section 10, "Say it once").
- Status: Fixed in [#132](https://github.com/lightningbolts/kestrel/pull/132).

**F-09. An Illinois appointment number shows as a bill ("AM 1040505"). Low.**
- Where: `/reps` for an Illinois address, vote grid.
- Status: Fixed in [#150](https://github.com/lightningbolts/kestrel/pull/150). "AM" is an Illinois appointment message, stored
  correctly as an appointment; vote rows now read "Appointment AM 1040505". The public `/votes` list labels them the same way in [#182](https://github.com/lightningbolts/kestrel/pull/182).

**F-10. Address search works.** Checked with a Seattle and a Springfield, Illinois address. No action.

### Bills

**F-11. "Latest action first" is topped by future-dated hearings. High.**
- Where: `/bills`.
- Saw: DC bills with a Dec 11, 2026 hearing listed as the latest action, ahead of real actions.
- Should: the last action is the latest action that has happened, not a scheduled one (DS section 4).
- Status: Fixed in [#140](https://github.com/lightningbolts/kestrel/pull/140) (K-90, normalizer: only past actions count as last) and [#141](https://github.com/lightningbolts/kestrel/pull/141) (web: each date shows the action on or before it, and Recent actions skips future ones).

**F-12. A bill's stage contradicts its last action. High.**
- Where: `/bills`: Arkansas HB 1295 "Died in House at Sine Die" shows stage "Passed committee";
  Mississippi "Died In Committee" shows "In committee".
- Should: a bill that died shows Died (DS section 4 and `lib/stages.ts`; citation corrected by Neon).
- Status: Fixed in [#140](https://github.com/lightningbolts/kestrel/pull/140) (K-90). Died actions move the bill to Died.

**F-13. "Have your say / Open official comment form" shows on an enacted bill. Medium.**
- Where: `/bills/wa/2025-2026/hb-1295`.
- Should: the comment link shows only while the bill can still be heard (DS sections 9 and 11;
  citation corrected by Neon).
- Status: Fixed in [#142](https://github.com/lightningbolts/kestrel/pull/142). Owner decision "Hide once final": the link shows at every stage except enacted, vetoed, or dead, or after the session ends (decision 0121).

**F-14. The bill page has no summary, fiscal note, who-signed-in panel, or cutoff line. Data.**
- Where: `/bills/wa/2025-2026/hb-1295`. Text, votes, as-of lines, and navy vote bars are correct.
- Status: Fiscal note panel fixed in [#183](https://github.com/lightningbolts/kestrel/pull/183) (decision 0138): the bill and text pages show OFM's newest package per version, amendment, and proposed substitute, with "Not parsed" and the link when a note did not parse. The notes load in K-94 ([#162](https://github.com/lightningbolts/kestrel/pull/162)). The rest is Data (summary job, CSI load, `core.session_cutoffs`).

### Home, hearings, civic tools

**F-15. Empty panels say "No source is recorded yet." when the source is known. Medium.**
- Where: home "This week in Olympia" and "Hearings you can speak at", `/hearings`, `/civic`,
  workspace home under an empty tracked-bills panel.
- Should: every panel shows its as-of time and source, including an empty one (AG section 8;
  DS sections 3, 9, and 11; citation corrected by Neon).
- Status: Fixed in [#133](https://github.com/lightningbolts/kestrel/pull/133). An empty panel shows the legislature's newest finished live read. The
  workspace panels show the line only when they have rows, because an empty list has no source.

**F-16. Home "Other legislatures" lists Washington and "United States", and does not match the
dashboards list. Medium.**
- Saw: Washington (the home state) and the United States in "other states"; Georgia missing;
  Mississippi and Oklahoma have bills but are not listed.
- Should: other states with data, and Congress called Congress (DS section 9).
- Status: Fixed in [#154](https://github.com/lightningbolts/kestrel/pull/154). Home "Other legislatures" is the DS section 9 tile map, from the same read as the `/dashboards` table, so Georgia, Mississippi, and Oklahoma now appear. Decision 0125 sets the tile link (the state's bills) and keeps Washington's square empty; the owner may revise either.

**F-17. `/hearings` heading says "Washington State Legislature" while its Legislature filter lists
22 jurisdictions. Medium.**
- Neon: misdiagnosed. The page shows one legislature; the "Legislature:" line is a switcher. The real
  issues are that the switcher is a link list rather than a Select (DS section 4), the h1 and title
  do not name the legislature, and Congress shows as "United States".
- Status: Fixed in [#154](https://github.com/lightningbolts/kestrel/pull/154). The switcher is a menu, and the heading and browser title name the legislature.

**F-18. `/civic` says "The cutoff dates for this session are not entered yet." Data.**
- `core.session_cutoffs` has no Washington 2025-2026 rows.
- Status: Data.

**F-19. Executive orders show both status and source wording ("In effect Active"). Low.**
- Where: `/executive-orders`.
- Status: No change. DS section 9 and decision 0071 require the plain status with the source's own
  words under it (Neon).

### Dashboards and the map

**F-20. "Residents per seat" says "not loaded" on every row, and Representation mode is a blank
map. Data.**
- Where: `/dashboards`. Census population is not loaded (decision 0084, K-77).
- Status: Data (K-77 census population load).

**F-21. Recent activity mode draws a blank map with no explanation. Medium.**
- Where: `/dashboards?mode=recent`. Every state has fewer than 20 bills with recent actions, so
  nothing is shaded, and the page does not say why.
- Should: a chart with fewer than 20 bills behind it shows a table instead (AG section 8), or at
  least says why it is blank.
- Status: Fixed in [#132](https://github.com/lightningbolts/kestrel/pull/132). The map line now says no state is shaded because each has fewer than 20
  bills behind the figure, and points to the table below (Neon's words, C-1).

**F-22. U.S. Senate and Legislators modes take 8 to 11 seconds before shading appears. Medium.**
- "Loading map." shows for more than 6 seconds. The map fetches all four shape sets in States view,
  and link prefetches compete with tile loads.
- Status: Fixed in [#157](https://github.com/lightningbolts/kestrel/pull/157). Two GPU calls (a test WebGL context and a read-back of the two-party hatch) took 25 to 50% of each load; both are gone, and the States view no longer loads shape sets it never draws. Median load in a browser without a GPU fell from about 3.0 s to 2.1 s in each mode. The 8 to 11 s did not reproduce.
- Caveat from the combination sweep: Chrome under automation only advanced the map while a tool
  touched the tab (tile requests started at each tool call, about 7 seconds apart), so these
  timings overstate the wait. Profile on a normal browser before acting on this.

**F-23. Senate mode leaves Ohio unshaded; Legislators mode leaves New York and Maine dark. Medium.**
- Status: Data (member rows for those states).

**F-24. "Bipartisan share" is "none" for most states. Data.**
- Status: Data (cosponsor rows; CA and IL still loading).

**F-25. Georgia, Hawaii, Minnesota, and New York show "No source yet" and an old session as "this
session". Medium.**
- Where: `/dashboards` table.
- Status: Fixed in [#143](https://github.com/lightningbolts/kestrel/pull/143) for the web part: the panel names the session it counts. The current sessions for these states load in K-96 (the peer session's special-session work).

**F-26. Congress row says "Not current" with an as-of time from today. Medium.**
- Cause (Neon): "Not current" fires if any adapter is stale while the time shown is the newest one.
- Status: Fixed in [#144](https://github.com/lightningbolts/kestrel/pull/144). "Not current" names the stale source and covers only that panel's sources.

**F-27. `/dashboards/wa` "Session pace" and "Most active committees" are empty. High.**
- Saw: "Nothing to count yet... No data is on file for this panel yet." The "Where bills stop" note
  says the committees with the most referrals are listed, but none are.
- Status: Fixed in [#145](https://github.com/lightningbolts/kestrel/pull/145) (pace, D-02) and [#149](https://github.com/lightningbolts/kestrel/pull/149) (committees, D-01). Neither was a
  missing load; both needed normalizer changes. The note that contradicts the empty list is N-08,
  fixed in [#133](https://github.com/lightningbolts/kestrel/pull/133).

**F-28. `/dashboards/wa` topic Trend table is all "none" and 0. Low.**
- Should: leave out rows with nothing to show (DS section 10).
- Status: Fixed in [#143](https://github.com/lightningbolts/kestrel/pull/143). Trend rows with no prior count say so instead of a blank.

**F-29. Changing a map mode is a full page navigation. Medium (raised by Neon).**
- Should: changing a mode redraws only the map and its legend (DS section 5).
- Status: Fixed in [#156](https://github.com/lightningbolts/kestrel/pull/156). Every mode, view, layer, and chamber change updates the address, and the table's sort links follow it, so a sort no longer jumps back to the opening mode (decision 0126).

**F-30. The map in light mode reads well.** Checked `/dashboards?mode=bills`. No action.

### Workspace

**F-31. Workspace Dashboard says "0 tracked bills" while the sidebar shows 2. High.**
- Where: `/w/click-platforms/insights`.
- Saw: plan-gate message plus five empty panels, each "Not counted yet: the dashboard job has not
  run"; "Counts refresh every 10 minutes" although the job never ran; Movers says odds come "after
  the pilot".
- Should: counts match the lists; a gated plan shows the gate, not empty panels (DS section 10 and
  AG section 8; citation corrected by Neon).
- Status: Fixed in [#132](https://github.com/lightningbolts/kestrel/pull/132). A Free workspace now sees the plan note alone.

**F-32. Dashboard (Insights) and Drafts are not in the workspace sidebar. Medium.**
- Status: Fixed in [#163](https://github.com/lightningbolts/kestrel/pull/163). Every plan's folder tree shows the Dashboard and Amendment drafts (decision 0122).

**F-33. Workspace home has only Activity and Table views. Low.**
- Lists have Board too. DS section 7 lists Activity, Table, Board, and Timeline.
- Status: Fixed in [#155](https://github.com/lightningbolts/kestrel/pull/155). Home, list, and client folders share one toolbar (Share, Export, chamber and sort menus) and the Activity, Table, Board, and Timeline views; the Timeline shows a table below 20 plotted bills (decision 0127).

**F-34. Free plan settings offer invites and Clients, which are Firm features. Medium.**
- Where: `/w/click-platforms/settings`.
- Status: Fixed in [#164](https://github.com/lightningbolts/kestrel/pull/164). Invitations are Team and Firm only, Team is capped at 10 seats counting open invitations, and Clients and the Client guest role are Firm only, checked in the server actions; the settings page shows a plan note instead of the forms (decision 0123).

**F-35. The share dialog has no domain-joining checkbox. Low.** DS section 7.
- Status: Fixed in [#168](https://github.com/lightningbolts/kestrel/pull/168). The owner ruled that a workspace's domain is the enabling admin's own verified email domain. The build (decision 0129) sets `verified_at` when the admin turns it on, refuses public mail domains such as gmail.com, and adds a narrow join path for non-members.

**F-36. "Your alerts" lists only followed legislators. Medium.**
- No bill or list alert settings appear, so the heading promises more than the page does (DS
  section 10).
- Status: Fixed in [#161](https://github.com/lightningbolts/kestrel/pull/161). Your alerts has Lists and Bills sections, and the bill page has a "Your alert" box; each is the user's own `app.alert_rules` row per channel, offered by email only, since no screen shows in-app deliveries yet; the Free plan shows the plan note instead (decision 0128). The owner asked us to choose the in-app bell's spot: it sits in the workspace account bar, and its build ([#169](https://github.com/lightningbolts/kestrel/pull/169), decision 0132) brings back In Kestrel for list, bill, and follow alerts.

**F-37. On a list, the Legislature menu defaults to Alabama while the placeholder shows
Washington numbers. Medium.**
- Where: `/w/click-platforms/lists/<id>`. Placeholder "HB 1234, SB 5678, ESSB 5001".
- Should: default to the workspace's home legislature (Washington).
- Status: Fixed in [#135](https://github.com/lightningbolts/kestrel/pull/135). The menu defaults to the legislature most of the list's bills come from,
  else the home state.

**F-38. The Legislature menu runs off the right edge of the window, and typing does not jump to an
item. Medium.**
- Should: menus stay on screen (DS sections 4 and 10; citation corrected by Neon).
- Status: Fixed in [#135](https://github.com/lightningbolts/kestrel/pull/135). A menu near the right edge opens leftward and is capped to the window;
  typing a letter jumps to the first match.

**F-39. List pages have the document title "Kestrel". Low.** Status: Fixed in [#135](https://github.com/lightningbolts/kestrel/pull/135).

**F-40. The workspace picker (`/w`) has no site header, no link back, and no sign-out. Low.**
- Status: Fixed in [#163](https://github.com/lightningbolts/kestrel/pull/163). The /w picker has the shared account bar (search, Public site, Sign out) and the breadcrumbs "Kestrel / Your workspaces".

**F-41. Adding bills to a list works.** ESSB 5167 resolves to SB 5167. No action.

### Layout

**F-42. At 570 px the top navigation overflows; "For organizations" is cut off with no scroll
cue. Medium.**
- Should: no horizontal page scroll at phone width (DS sections 4 and 10).
- Status: Fixed in [#138](https://github.com/lightningbolts/kestrel/pull/138). The public header has a phone menu.

**F-43. The bill filters run past their panel on a 320 px phone. Low.**
- Where: `/bills` at 320 px: the search box and the "Last action from … to …" pair end about 14 px
  past the filter panel's right edge (found while re-testing the phone header).
- Cause: the `.filters` grid sized its one column to the widest field, and the date fields could not shrink.
- Should: every field stays inside the panel (DS section 4, phone layout).
- Status: Fixed in [#147](https://github.com/lightningbolts/kestrel/pull/147).

## Dashboard and map combinations

The owner asked for every dashboard combination to be tried. This section lists every control
from the code (`apps/web`), the combinations run against the live site in Chrome on 2026-11-25,
the result of each, and what was found. Results: **D** renders with data, **E** empty (with the
panel's own empty message), **n** the source line said "No data is on file" under real data,
**404** no such page.

### Controls

| Page | Control | Values |
| --- | --- | --- |
| `/dashboards` map | View (`view`) | States, Districts |
| | States mode (`mode`) | Bill activity, Recent activity, Legislative pace, Enactment rate, Time to passage, Bipartisan sponsorship, Rising topic, Legislators, U.S. Senate, Representation |
| | Chamber (`chamber`, Representation only) | State house, State senate |
| | Districts layer (`layer`) | Congress, State senate, State house |
| | Shade by (`overlay`) | Party, Bills sponsored, Legislator score, District shape |
| | Score (`score`, with Legislator score) | Party unity, Missed votes, Bipartisan sponsorship |
| | Borders (client) | Shown, Hidden |
| | Full screen (client) | Off, On, Escape to leave |
| | Find an address, Drop a pin (client) | Covered in the first pass (F-16) |
| `/dashboards` table | Sort (`sort`, `dir`) | Name, Introduced, Enacted, Enactment rate, Acted on in 7 days, Actions a week, Median days, Bipartisan share, Rising topic; ascending and descending |
| `/dashboards/[scope]` | Legislature | 53 scopes: Congress (`us`), 50 states, DC, Puerto Rico. No other controls: each page shows its current session |
| `/dashboards/districts/[map]` | Map | 154 maps (each chamber, and each state's U.S. House map) |
| | Shade by, Score | As on the national map |
| `/dashboards/figures/[id]` | Figure, `page` | Every figure linked from the 53 dashboards (403) |
| `/w/[ws]/insights` | Client (`client`) | Not reachable: the test workspace is on the Free plan, which now shows only the plan note (F-31) |
| Every page | Theme | Light, Dark (Match device follows the system) |
| Every page | Width | Desktop (1456 px), phone (386 px) |

Chamber, party, position, and time range are not dashboard controls: each panel splits by chamber
itself, party and position appear only as colors, and every panel counts the current session.

### Coverage

| Area | Combinations | Tried | Result |
| --- | --- | --- | --- |
| Legislature dashboards | 53 scopes × 11 panels | 583 of 583 | All 53 return 200 in 0.2 to 1.3 s. Panel results below |
| National map, States view | 10 modes, plus 2 chambers in Representation | 11 of 11 | Legend and words match each mode. D-05 on the pace legend; F-20, F-21 as before |
| National map, Districts view | 3 layers × 6 shadings | 18 of 18 | All shade, and the legend and words match the selection. Score and sponsor shadings cover few states (D-04) |
| Borders, full screen | Each, on States (Bill activity) | 4 of 4 states | Both work; D-06 on their pressed state |
| Theme | Light and Dark × States (Bill activity, Legislators) and Districts (Congress, Bills) | 4 of 4 pairs | Both themes draw and label correctly. Restored to Dark afterward |
| Phone width | States (Bill activity), Districts (Congress, Party unity), WA, CA, and U.S. dashboards, the WA House map with Bills | 6 pages | No page scrolls sideways; wide tables scroll in their frames. The Chrome window would not resize, so these ran in a 390 px frame on the same site |
| Table sort | 9 keys × 2 directions | 18 of 18 | Each sorts its column, marks it with `aria-sort`, keeps Congress first and unloaded states last |
| District map pages | 154 maps, default shading | 154 of 154 | All 200 (median 0.47 s, slowest `ga-upper` 2.2 s), each with rows and a source line |
| District map pages × shading | 7 maps × 6 shadings | 42 of 42 | Every row filled on WA House and Senate, CA Assembly, NY Senate, Texas U.S. House, OK House. `ne-upper` is a 404 because Nebraska's map is `ne-legislature`, which loads |
| Figure pages | Every figure on the 53 dashboards | 403 of 403 | All 200 (median 0.38 s). The 36 that list no bills are "Acted on in 7 days" and "Actions a week" figures of 0 in 18 states between sessions, which is correct |
| Workspace dashboard client filter | | 0 | Not reachable on the Free plan (see above) |

Pairwise coverage: every value of each map control was run once; mode × chamber and layer ×
shading × score were run in full; theme and width were each run on both views. Borders and full
screen were run on one mode, because they are client toggles that do not depend on the mode.

### Panel results by legislature

Columns: summary, makeup, pace, topics, bottlenecks (where bills stop), passage time, sponsors,
sponsor success, bipartisan, committees, unity.

| Legislatures | Result | Cause of each E |
| --- | --- | --- |
| Congress (`us`) | D D D D D D D D D D D | None |
| AL, AK, AZ | D D D D D D E E E E E | D-04 sponsors and votes; D-01 committees |
| AR, CA, IL, MA, NJ, NY, NC | D D D D D D E E E E D | D-04; D-01 |
| OR | D D D D D D E E E E E | D-04; D-01 |
| DC | D D D D D E E E E E E | No bill this session has passed a first chamber; D-04; D-01 |
| GA, HI, MN, MS, OK, TX, VA | Dn Dn Dn Dn Dn Dn Dn Dn Dn En Dn | D-03 (the n); D-01. TN is the same with bipartisan E |
| WA | D D En D D D D D D E D | D-02 pace; D-01 committees |
| CO, CT, DE, FL, ID, IN, IA, KS, KY, LA, ME, MD, MI, MO, MT, NE, NV, NH, NM, ND, OH, PA, PR, RI, SC, SD, UT, VT, WV, WI, WY | En D En En En En En En En En (no unity) | Bills not loaded yet: the page says so (F-25) |

### Findings from the combination sweep

**D-01. "Most active committees" is empty for every state. High.**
- Where: every `/dashboards/[state]`, panel `committees`. Saw: "Nothing to count yet for this
  session." Congress fills.
- Traced: `ml.dashboard_panels` scope × `committees` has no `ml.dashboard_figures` rows. The job
  (`services/ml/.../dashboards/panels.py`, `committees`) counts `core.bill_actions` with a
  `committee_id`. The normalizer sets that id from `committee_source_key`
  (`pipeline/commit.py:424`), which only the Congress adapter fills
  (`congress/billstatus.py`). The Open States source drops the committee it reads
  (`openstates/source.py:507`), and the Washington adapter sets none (`wa_wslws/history.py:160`).
- Should: the most active committees per chamber (spec section 7).
- Status: Fixed in [#149](https://github.com/lightningbolts/kestrel/pull/149) (K-88, peer): the Open States and Washington adapters link each action to its committee.

**D-02. Washington "Session pace" is empty. High.**
- Where: `/dashboards/wa`, panel `pace`; also no source line.
- Traced: `panels.py` `pace` writes `{"noStartDate": true}` and no figures when the session's
  `core.sessions.start_date` is null. The Washington adapter writes its biennium with no start or
  end date, so pace has no day to count from, and its prior sessions have none either.
- Should: bills introduced and passed to date against the same day of the three sessions before.
- Status: Fixed in [#145](https://github.com/lightningbolts/kestrel/pull/145) (K-89): the adapter writes each biennium's dates from the feed.

**D-03. Panels with data say "No data is on file for this panel yet." Medium.**
- Where: every panel on GA, HI, MN, MS, OK, TN, TX, VA, and the not-loaded states. The line also
  dropped the "Counted" time.
- Traced: the job's `set_sources` lists the runs behind the panel's rows that finished as
  succeeded or partial; these rows came from runs still going or from backfills, so the list is
  empty, and `PanelSource` printed the not-on-file message for any empty list.
- Status: Fixed in [#133](https://github.com/lightningbolts/kestrel/pull/133). A panel with no run behind its rows now cites the legislature's newest
  live read, says "No source is recorded yet." when there is none, and always says when it was
  counted.

**D-04. Sponsor, sponsor success, bipartisan, and unity panels are empty in 12 legislatures; the
Districts score and sponsor shadings cover few states. Data.**
- Where: AL, AK, AZ, AR, CA, IL, MA, NJ, NY, NC, OR, DC. Each panel says why ("Sponsor records are
  not available for this session yet." or "No floor roll calls are recorded for this session
  yet.").
- Status: Data (sponsor and roll-call rows; CA and IL sponsor rows are still loading).

**D-05. The pace and district shape legends share bin edges. Low.**
- Where: `/dashboards?mode=pace` reads "0 to 8, 8 to 16, 16 to 24, 24 to 32"; District shape reads
  "0.04 to 0.22, 0.22 to 0.41". A value on an edge falls in the lower step.
- Status: Fixed in [#158](https://github.com/lightningbolts/kestrel/pull/158). Continuous steps read "0 to 8", "Over 8 to 16" (Neon's patterns); an edge value stays in the lower step.

**D-06. "Show borders" and "Exit full screen" are announced as pressed. Low.**
- Where: the map tools. The buttons change their label to the action and also set
  `aria-pressed="true"`, so a screen reader reads "Show borders, pressed" while borders are hidden.
- Should: a button that names its action carries no pressed state (DS section 10, accessibility).
- Status: Fixed in [#135](https://github.com/lightningbolts/kestrel/pull/135).

**D-07. Oklahoma's dashboard shows the 2024 Regular Session. No change.**
- Only Oklahoma's 2024 sessions are loaded (`/bills?state=ok` lists 2024 Regular and 2024 Third
  Special), so the label is accurate. Data, with F-25.

## New findings from Neon's review

Neon read the code behind each screen and found these. Each is marked **(Neon)**.

| ID | Finding | Severity | Status |
| --- | --- | --- | --- |
| N-01 (Neon) | `SourceLine` keeps the first row's time per source, not the newest. | High | Fixed in [#133](https://github.com/lightningbolts/kestrel/pull/133) |
| N-02 (Neon) | The `--bad` color is fuchsia in dark mode and red in light mode, which AG section 8 reserves for Republicans. | Medium | Fixed in [#165](https://github.com/lightningbolts/kestrel/pull/165): light `--bad` is plum #86198F, the partner of dark magenta, by the owner's call (decision 0130) |
| N-03 (Neon) | Source lines print Pacific time on other states' pages. | Medium | Fixed in [#144](https://github.com/lightningbolts/kestrel/pull/144) |
| N-04 (Neon) | Empty panels on member pages and home "Other legislatures" have no source line. | Medium | Fixed: member pages in [#153](https://github.com/lightningbolts/kestrel/pull/153), home "Other legislatures" in [#154](https://github.com/lightningbolts/kestrel/pull/154) |
| N-05 (Neon) | Cosponsored counts and scores are not linked, a missing count shows 0, and "Ideal point" is jargon. | Medium | Fixed in [#153](https://github.com/lightningbolts/kestrel/pull/153) |
| N-06 (Neon) | "House" is hard-coded for Assembly and House of Delegates states, and at-large seats read "District AL". | Medium | Fixed in [#139](https://github.com/lightningbolts/kestrel/pull/139) |
| N-07 (Neon) | Dashboard Movers loses position colors and prints "Up 0 points". | Medium | Fixed in [#143](https://github.com/lightningbolts/kestrel/pull/143) |
| N-08 (Neon) | Where bills stop and Party unity print their notes on empty panels. | Medium | Fixed in [#133](https://github.com/lightningbolts/kestrel/pull/133) |
| N-09 (Neon) | "Not current" uses every source's staleness, and the state page says "Out of date" for the same thing. | Medium | Fixed in [#144](https://github.com/lightningbolts/kestrel/pull/144) |
| N-10 (Neon) | Home hearings stop at 8 and floor votes at 6 without saying so. | Medium | Fixed: both lists say how many they show in [#154](https://github.com/lightningbolts/kestrel/pull/154), and [#166](https://github.com/lightningbolts/kestrel/pull/166) adds `/votes`, a public page of every floor roll call, by the owner's call (decision 0131); the home link to it follows #154 |
| N-11 (Neon) | Breadcrumbs on `/reps` and `/hearings` are plain text. | Medium | No change: the breadcrumb root is already a link; [#154](https://github.com/lightningbolts/kestrel/pull/154) adds a test |
| N-12 (Neon) | The member page skips `PageShell`, and `/reps` puts a `<p>` source line inside the meta line. | Medium | Fixed in [#153](https://github.com/lightningbolts/kestrel/pull/153) |
| N-13 (Neon) | The phone folder drawer has no Close button or dialog role. | Medium | Fixed in [#163](https://github.com/lightningbolts/kestrel/pull/163): the open drawer is a modal dialog with a "Close folders" button |
| N-14 (Neon) | Roll-call grid column headers are unlinked names with no party. | Medium | Fixed in [#153](https://github.com/lightningbolts/kestrel/pull/153) |
| N-15 (Neon) | List pages lack Activity and Timeline and the toolbar; the dashboard lacks the Fiscal roll-up. | Medium | Views and toolbar fixed in [#155](https://github.com/lightningbolts/kestrel/pull/155). The bill page fiscal note panel is [#183](https://github.com/lightningbolts/kestrel/pull/183); the Fiscal roll-up itself is K-66, a Team feature not yet built, and it reads the same notes K-94 ([#162](https://github.com/lightningbolts/kestrel/pull/162)) loads |
| N-16 (Neon) | Former members' pages give no end date. | Low | Fixed in [#153](https://github.com/lightningbolts/kestrel/pull/153) |
| N-17 (Neon) | Lowercase empty labels, "United States" for Congress, a repeated "Next week" link, and a "Trifecta" note. | Low | Fixed in [#154](https://github.com/lightningbolts/kestrel/pull/154). The trifecta note stays: decision 0016 chose to show it |

## Follow-up work

- Normalizer: F-02 (duplicate people from the roster), F-11 (future actions as the last action),
  F-12 (died bills keep their stage), F-09 (Illinois amendment votes), D-01 (action committees from
  Open States and Washington), D-02 (Washington session dates).
- Owner decisions: F-13 (when to hide the comment link), N-02 (the error color).
- Data loads: F-14, F-18, F-20, F-23, F-24, F-25, F-27.

## Test changes made and undone

- Added HB 1295 and SB 5167 to the workspace list "Test", then removed them.
- Switched the theme to Light, then back to Dark (twice: first pass and combination sweep).
- Looked up an Illinois address, which replaced the saved district; restored Washington LD-1 with
  Bothell City Hall's public address.

## Not checked

- A read-only production query to confirm F-01 (sessions without `start_date`) and F-02 (duplicate
  open roles) was refused by the session's permission check, so both causes come from reading the
  code and the pages.
- The workspace dashboard's client filter: the test workspace is on the Free plan, so the page
  shows only the plan note.
- Map load times: Chrome under automation advanced the map only when a tool touched the tab, so no
  timing in this file measures what a reader waits (see F-22).
- Phone width ran in a 390 px frame inside the page, because the Chrome window would not resize.
