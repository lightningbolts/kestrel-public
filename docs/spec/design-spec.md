# Kestrel Design Spec

Nov 19, 2026 · Kairui Cheng. Redesign foundation Dec 2, 2026 (decision 0447).

## 1. Direction

Kestrel should read like a well-kept public record set in a calm, modern page: warm paper, navy ink, large serif headings, generous space, and thin rules instead of boxes. The redesign of December 2026 (decision 0447) keeps the record's roles and meanings and drops most borders: sections are told apart by space and by tone (a white band on the paper page), type sizes carry more contrast, and controls are soft pills. The approved mockup boards (Home, Bills, Bill, Person, Vote, Hearings, State dashboard, Civic tools, the workspace activity, table, board, timeline, and client views, Search and menus, each in light and dark) are the working reference; where this spec and a board disagree, this spec wins. The bill text search board is a proposal waiting on the owner, not part of the approved look.

| Who | What they open first | What the design must make fast |
| --- | --- | --- |
| Lobbyist or firm analyst | Workspace activity feed | What moved since I last looked, for which client, and who voted how |
| Advocacy or campaign staff | A folder or list, then a vote page | Which members to call before the next vote |
| Lawyer or policy reader | Bill page, text tab | What each version changes, word by word |
| Reporter or editor | Vote page | Party breaks, close margins, members who changed sides |
| Resident | Public home, address search | Who represents me and how they voted |

**The one signature element.** Yellow marks only what is new since the person last looked: a pale fill with a 2 px ring of the same color. Nothing else on any page uses yellow, so it always means one thing.

**The second signature element.** Votes are shown seat by seat. Every count on a vote page can be traced to named members through the seat chart, the district map, or the roll call.

**What stays the same.** Routes, data, and queries; every panel reads the precomputed tables it reads today; pages render on the server and work with scripts off; the seat charts and the tile map are plain HTML drawn on the server; the three font families; party colors, navy support, amber oppose, Aye and Nay; every panel names its source and as-of time, now as a short line in the section head; every number links to the bills behind it; the keyboard, search, and side panel.

**The look of each page** (the page tasks K-378 to K-383 build these layouts on the shared parts below):

| Page | Look |
| --- | --- |
| Home | The full-window 2026 map on a dark band (decision 0857), the address pill, "This week" with a ruled list of recent actions, one bill's connections, its versions, a white band with the latest notable floor vote (its result as a serif heading, the party table, links to every member's vote and the bill, and the seat arc), where bills stop, one member's votes, recent votes, and Kestrel for organizations. |
| Bills | Breadcrumbs and the title, then the filters on the page itself (search pill, legislature, chamber and sponsor role as segmented controls, stage, topic, dates) instead of in a box, then a count line and Sort by, then the bill list as a ruled table with a ghost Track button on each row and the pager. On phones the filters fold and rows stack. |
| Bill | The title in 56 px serif with a lede (introduced, by whom), the stage pips and plain status, then sections on the page and in white bands: Votes (each roll call with its tally and seat chart), History as a ruled table, Text, and an aside with the sponsor, cosponsors, your representative, and the committee as 22 px headings over plain lists. |
| Person | The name as the title, a lede of district, years, and bills, Follow and contact actions, then Scores as figures, Bills sponsored and Voting record as ruled tables with their filters as pills and segmented controls, and Committees and Offices in the aside. |
| Vote | The motion as the title, a lede with the result and counts by party, Votes by party as a table beside the seat arc, Every seat with its three controls, Broke with their party, the full roll call with filter and search, and other votes on the bill. |
| Hearings | The title, a lede counting the hearings, the legislature switch, then one section per day under a 26 px serif date with a ruled table of time, committee, bills, and Sign up to testify. |
| State dashboard | The state's name as a large title with a lede of the session's totals, then every panel in today's order, alternating paper and white bands: This session as figures, Chamber makeup with seat arcs, Session pace, Topics, Trend, down to Executive orders, each with its note and source line in its head. |
| Civic tools | The title, then each part as its own band, alternating white and paper: contact your legislators, testify or comment, voting, how a bill becomes law, and the deadlines table. |
| Workspace | The new-since-last-visit bar, "Pick up where you left off", the view switch (Activity, Table, Board, Timeline) as a segmented control beside Share and Export, and the sidebar. Activity is grouped by day under 22 px serif dates; Table is a ruled table with stage pips, sponsor and party, the position menu, client, and Remove; Board is a column per stage; Timeline is a chart at 20 or more bills that pans and zooms (wheel, drag, pinch, keys; Zoom out, Zoom in, Fit, Today, and Week / Month / Quarter / Year; decision 0520) and a table below 20, both with the session cutoffs. A client view is the same views under the client's name. |
| Search and menus | The search dialog (rounded, 60 px input row, grouped results, key hints), closed and open menus, the position menu with each grade's help line and its toast, the address suggestions, checkboxes, the chamber switch, and the keyboard shortcuts dialog. |

## 2. Patterns we avoid

These patterns made earlier prototypes read as generated. Each one has a replacement.

| Avoid | Do instead |
| --- | --- |
| Small all-caps labels with wide letter spacing above every block | Sentence-case labels at 13.5 px, weight 500, in the second ink |
| Colored letter squares ("D", "C", "$") in front of names | The name as an underlined link, then a party-colored suffix such as D-15 |
| A marketing hero with a slogan and two buttons, except on the home page and For organizations (decision 0857) | A dateline and one plain line of fact in large serif |
| A row of big-number stat tiles in boxes or cards | Up to three figures in a row with no box, each a 44 px serif number over a plain caption, or numbers inside a sentence |
| Every block in a bordered card | Sections told apart by space and by a white band; tables with rules between rows and no outer box |
| Monospace for dates, counts, and labels | Monospace only for bill numbers and key hints; other numbers use tabular figures in the body face |
| Colored outline badges for every stage | An 8-step pip bar plus the stage name in plain text |
| Yellow used for emphasis or warnings | Yellow only for "new since you last looked" |
| Middle dots joining metadata, arrows after link text | Commas and full sentences; links say where they go |
| Repeated "sample data" notes on every page | One site footer on every page, with the source statement once (decision 0205) |
| Native browser dropdowns with the browser's own arrow | The themed select with the site's chevron, the segmented control, and the menu components (section 4) |
| Decorative gradients, glows, emoji, and filler copy | Flat tone, thin rules, and plain words |
| Full-page re-render when a filter or map selection changes | Redraw only the panel that changed; scroll position stays |

## 3. Color and type

The palette is paper, ink, and navy, with party colors kept for party meaning and one scale for every "how much" view. Dark mode keeps every role, with one dark counterpart for each color (decision 0447): blue still means Democrats, red Republicans, navy support, amber oppose, yellow new. Ordered scales flip in dark, so the strongest step is the lightest and still stands out most. Dark mode follows the device setting unless the footer switch picked Light or Dark; the stylesheet holds the dark values twice (for the device setting and for the switch) and the two blocks are identical. Check boxes, radios, sliders, progress bars, and file buttons are drawn by the site in each theme, and date fields open the site's calendar (decision 0863); what remains of a native control follows the theme through `color-scheme`.

**Core tokens**

| Token | Light | Dark | Use |
| --- | --- | --- | --- |
| `--bg` | #F4F2EE | #14181E | Page background (warm paper); the browser bar's color |
| `--surface` | #FAF9F7 | #181C23 | Footer band, boxes that remain, side panel |
| `--raised` | #FFFFFF | #1B2029 | White bands, inputs, menus, dialogs, the selected segment |
| `--sunk` | #EFECE7 | #272D37 | Hovered and active menu items, pressed areas, tag backgrounds |
| `--track` | #E9E6E0 | #232933 | The segmented control's track |
| `--line` / `--line-strong` | #DCD8D0 / #B8B2A8 | #313844 / #4D5563 | Row rules and menu edges / control rims |
| `--ink` | #1A2332 | #E7EAEF | Text, the toast's fill |
| `--ink-2` | #3A4556 | #C2C8D1 | The second ink: ledes, labels, control text, unselected segments |
| `--muted` / `--faint` | #5C6573 / #8A919C | #9AA3AF / #6E7684 | Secondary text, counts, sources, placeholders / non-text marks only (under 4.5:1 as text) |
| `--navy` / `--navy-hover` | #1F3D61 / #12263F | #93B4DD / #BCD1EA | Primary button, links, selected states, stage pips / a primary button under the pointer |
| `--hl` | #FFF0A8 | #433710 | New since you last looked, nothing else; drawn with a 2 px ring of itself |
| `--ok` / `--bad` / `--warn` | #166534 / #86198F / #9A4A06 | #4ADE80 / #E879F9 / #D6A77A | Passed / failed / party-break row marker and hearings |
| `--ring` | navy at 15% | #93B4DD at 28% | The soft ring around an open menu button or a focused mockup field |
| `--header-bg` / `--header-line` | paper at 88% / ink at 8% | page at 86% / black at 28% | The sticky header over a blur of the page, and its hairline |

**Meaning colors**

| Token | Light | Dark | Use |
| --- | --- | --- | --- |
| `--dem` / `--rep` / `--ind` | #2563EB / #DC2626 / #6B7280 | #6E97F2 / #EC7474 / #8D95A1 | Party only: name suffixes, seats, district tiles |
| `--dem-ink` / `--rep-ink` / `--ind-ink` / `--amber-ink` | #1D4ED8 / #B91C1C / #4B5563 / #A14A0A | #86A8F7 / #F29191 / #A7AFBA / #DC9752 | Party and oppose text, 4.5:1 or more on every surface |
| `--dem-pale` / `--rep-pale` / `--ind-pale` | #C3D2F4 / #F2C2C1 / #C9CBD0 | #4A6BB0 / #B05256 / #6A717D | Nay in "party and vote" views, always beside the full color and a legend |
| `--yea` / `--nay` / `--nv` | #1F3D61 / #A89F91 / #E2DED7 | #93B4DD / #8A8174 / #2A303B | Aye / nay / not voting, in vote bars and "vote only" views |
| `--amber` | #B45309 | #EBA457 | Oppose marks |
| `--s1` to `--s4` | #C9D5E3, #93AACA, #5D7FAA, #1F3D61 | #456A96, #4E79A7, #6286B3, #93B4DD | Ordered scales: bill counts on the map, tenure, party unity, Gantt phases. Dark runs the other way, so `--s4` stands out most, and every dark step is 3:1 or more on `--surface` (decision 0394); the mockup's two palest dark steps are lifted to 3:1 in the same hue (decision 0447). |
| `--pos-s3` to `--pos-s1` / `--pos-o3` to `--pos-o1` / `--pos-n` | #1F3D61, #5D7FAA, #93AACA / #8A3A06, #B45309, #E8A46A / #B8BEC7 | #93B4DD, #6286B3, #4E79A7 / #CC8C4C, #EBA457, #8D5D2C / #586170 | Position swatches: strong, plain, and conditional support in navy shades; the oppose grades in amber shades; gray for neutral, concerns, and monitor (decisions 0141 and 0143) |
| `--broke-bg` | #FAF6E9 | #2B2716 | A roll call row that broke with its party |

The map keeps its own tokens (`--map-*`, decision 0088). Answers that are different kinds, with no order among them, use `--map-k1` to `--map-k5` (decision 0961), never the ordered scale. Aye and nay never use green and red, because red already means Republican. Every text color passes 4.5 to 1 on every surface it sits on (`--bg`, `--surface`, `--raised`, `--sunk`, `--track`, and `--hl`), and every mark that carries meaning on its own passes 3 to 1 on `--surface`, in both themes; `test/k377-tokens.test.ts` computes both from the stylesheet.

**Typefaces**

| Family | Role |
| --- | --- |
| Source Serif 4, weight 600 | Page titles, section and sub-section headings, big figures, the brand, bill text and summaries |
| DM Sans | Everything else: body, tables, labels, controls |
| JetBrains Mono, weight 600 | Bill numbers (HB 1427), key hints, and code in a Markdown note (decision 0302) |

All numbers use tabular figures so columns line up. Headings use sentence case and `text-wrap: balance`.

**One type scale** (decisions 0083 and 0447). Every text size is a named token:

| Role | Token | Size | At 900 px and below | Other |
| --- | --- | --- | --- | --- |
| Page title | `--text-title` | 56 px | 36 px | Line height 1.06, letter spacing -0.02em |
| Section heading | `--text-section` | 36 px | 28 px | Line height 1.1, letter spacing -0.015em |
| Sub-section | `--text-sub` | 22 px | | Line height 1.25; aside headings |
| Big figure | `--text-display` | 44 px | 36 px | A vote tally, a stat |
| Lede | `--text-lede` | 18 px | 17 px | In the second ink, at most 40em wide; also a summary and a day's heading |
| Body | `--text-body` | 15 px | | Line height 1.5 |
| Rows | `--text-row` | 14.5 px | | Table cells, lists, menu items |
| Small | `--text-small` | 13.5 px | | Notes, meta lines, breadcrumbs, sources, captions, labels, table heads |
| Controls | `--text-control` | 14 px | | Navigation links, buttons, segments |

A fourth-level heading over a list ("Committees" on a member card) is small, weight 600, muted. The 16 px address field and the 11.5 px key hint are the only other sizes. A heading sits 12 px above what it heads, and a source line sits 8 px under what it describes.

## 4. Page frame and components

Every page uses one frame: the sticky header, then a Back link and breadcrumbs, a metadata line, a serif title, a lede where the page has one, and actions on the right, then sections whose head puts the heading and its short source line on one baseline row (wrapping on a phone), then the footer. In code the frame is one component (`PageShell`), so no page sets its own width, padding, or head spacing. Pages with a side column use a 320 px aside with 48 px between columns (24 px for a vote page's inner panels).

**Header.** Sticky at the top, 56 px tall, the page color at 88% (86% in dark) over a blur of the page behind it (`backdrop-filter: saturate(1.4) blur(14px)`), with a hairline rule under it. The brand is the Kestrel mark alone, in navy, 32 px wide in a 44 px tall target (decision 0957); the section links at 14 px in ink, navy under the pointer, and the current page navy at weight 600 (each link holds its bold width, so marking one current moves nothing); the Search pill with its `/` key hint (the hint hides at 900 px and below); and Sign in, or Workspace when signed in, as a quiet navy link. A signed-in header leaves "For organizations" out of the row (it stays in the Menu and the footer) so the alert bell and avatar fit (decision 0598). Below 1240 px the section links move behind the Menu, a pill that opens a rounded card of links as a `<details>` disclosure (decision 0120).

**Footer.** Every page, public and workspace, ends with one footer (decision 0205), a quiet band: a 1 px rule, the surface color, 36 px above and 44 px below, small text in the second ink and muted color. Four columns of links to the main sections (Legislatures, People, Take part, Data; two columns at 640 px and below), then under a rule the source statement ("Kestrel shows only data published by legislatures, Congress, government agencies, and the Census Bureau."), the owner line ("Kestrel is owned and run by Click Platforms LLC."), the "Open bills in" switch, and the color scheme switch. Its links go only to pages that exist.

**Page widths.** Each page uses one of three widths. No other width appears on a page container.

| Width | Max width | Use |
| --- | --- | --- |
| Wide | 1,240 px | Tables, maps, dashboards, the workspace and its picker, and any page with an aside. Signed-in pages under the account bar start on the workspace line (section 7, decision 0912). |
| Reading | 820 px | Prose and one-column tools: the `/reps` address form |
| Form | 480 px | Sign-in and sign-up cards |

The account, account AI models, assistant, crawler (`/bot`), privacy, and terms pages keep the full site frame (wide) instead of the reading width (owner decision 2026-12-18, decision 0791); only the `/reps` address form reads at 820 px.

The invitation and unsubscribe pages are the 720 px card of section 7, not a page width. Gutters are 28 px, and 16 px at 900 px wide and below (`--gutter`).

**Bands and spacing.** A page is a stack of sections. Sections sit 80 px apart (48 px at 900 px and below, `--section-gap`); a section that should stand apart sits on a white band (`.band`, `--raised`), so the page alternates paper and white with no borders. Inside a section, gaps come from 4, 8, 12, 16, 24, and 40 px. The page head sits 24 px above the first section. Spacing lives in the stylesheet as named classes, never as one-off inline values. An inline style is allowed only for a value computed from data, such as a vote bar's width.

**Pages and lists.** No list ends without saying so. Any list that can pass one screen shows one page at a time, with a pager line under it: what this page holds ("Bills 101 to 200 of 312."), then "First page", "Previous page", and "Next page" links where they exist. A pager link keeps every other filter on the page. A list that can show more than one legislature offers "All legislatures" first in its legislature menu; a page about one place (one state's dashboard, a form that adds one bill) keeps its own (decision 0912).

| List | Page size | How it pages |
| --- | --- | --- |
| Public bills and search | 50 | Keyset: "Next 50 bills" after the last bill shown |
| A person's bills sponsored | 25 | Keyset, as above |
| Session vote grid | 40 roll calls | Keyset, newest first, "Show older roll calls" |
| Floor votes, all legislatures | 50 roll calls | Keyset, newest first, no count; one legislature's list keeps page numbers (decision 0912) |
| Hearings | 7 days | One week per page, "Earlier week" and "Next week" |
| Workspace activity feed | 100 events | Keyset, newest first, "Older activity" |
| Workspace bill tables (tracked bills, a list, a client) | 100 | Page numbers; the board view shows every bill |

Keyset pages follow the bill order every bill list uses: latest action first, bills with no action last, then the bill number. A deep page costs no more than the first. A cursor that names no row shows an empty page with a link back to the first.

**Loading.** While a page loads, it shows a skeleton of that page: blocks in `--sunk`, at the page's own width (wide, reading, or form, from the one table the pages use) and in the page's rough shape (the head, filters, panels, tables, and any aside), so nothing moves sideways when the page arrives. The blocks carry a slow, faint shimmer: one band, mixed from `--sunk` toward `--line`, sweeps across the window every 2.4 seconds, in both themes. Under `prefers-reduced-motion: reduce` the blocks stay still (decision 0201). The navigation stays in place. A list or filter change redraws only its panel (section 2). Only what changes loads: pages that share a head and a tab row (the workspace settings tabs) share one layout, so moving between them keeps the head and the tabs on screen, marks the new tab at once, and shows a skeleton of the body alone (decision 0651). A page opened directly arrives whole, with no skeleton, so it reads the same with scripts off and a missing record still answers HTTP 404; the skeleton shows only while a scripted reader moves to another page, detail pages included (decisions 0068 and 0201). In the workspace, pages that never 404 also stream their skeleton, from a `loading.tsx` or, only when the page is opened directly, at once: the bar and the folders come first, the page fades in over its skeleton, and the dots and the viewed count ease in as they are read, moving nothing (decisions 1003 and 1005).

| Component | Rules |
| --- | --- |
| Section head | The heading (36 px serif) and its short source or as-of line (13.5 px, muted) on one baseline row, the line at the right, wrapping under the heading on a phone (`.section-head`, `.k-head`, `.k-src`). |
| Section aside | A 22 px serif heading, then a plain list. No box. |
| Table | No outer box: muted 13.5 px heads at weight 500, a 1 px rule between rows, figures right-aligned, cells on the first line's baseline (`.k-tbl`; the older `.t` tables have the same heads and rules). |
| Box | Kept only where a page has not moved to bands yet, and around the bill text: surface color and a 1 px line. |
| Name link | Person, committee, and PAC names are underlined text (underline in `--line-strong`, navy on hover). A person's name is followed by a party suffix such as D-15. Clicking opens the side panel; Cmd-click opens the full page. |
| Bill number | Monospace, weight 600. Gets the yellow mark inside the workspace when it has new activity. One click on a bill number, its title link, or its row opens the full bill page. A reader who chose "Open bills in: Preview" gets the side panel instead (decision 0222). That switch, Full page or Preview, sits in the footer beside the color scheme switch; it is kept in the browser and, for a signed-in reader, on their account. Cmd-click, Ctrl-click, and middle-click always open the full page in a new tab. |
| Stage | 8 small pips, filled up to the current stage, then the stage name. |
| Result | "Passed" or "Adopted" in `--ok`, "Failed" or "Not adopted" in `--bad`, always as words. |
| Vote mark | A 10 px filled square for Aye, an empty square for Nay, a dotted square for Excused or Absent, each followed by the word. |
| Figures | Up to three in a row, each a 44 px serif number (36 px at 900 px and below) over a 15 px caption in the second ink, no box; the number links to the bills behind it. |
| Buttons | Pills. Primary: navy fill, white text (the raised color in dark), darker navy under the pointer. Plain (ghost): no fill, a `--line-strong` rim that turns navy under the pointer. Quiet: a navy text link, underlined under the pointer. |
| Fields | 44 px pills on `--raised` with a `--line-strong` rim, 15 px text, 16 px inside padding; the rim turns muted under the pointer and navy on focus, inside the 2 px navy focus outline. A text area is the same with 14 px corners. A label sits 6 px above, 13.5 px at weight 500 in the second ink. |
| Select | Custom menu with a check on the chosen item, arrow keys, Enter, and Esc. Options may carry a second line of help text. The closed control is a field pill with the site's chevron, as wide as its longest option, so choosing a shorter or longer option never changes its width; open, its rim is navy with a soft ring. Until the page's scripts run, and for a reader without them, a native select with the same look stands in (decision 0067). A plain native select also draws the site's chevron in each theme's ink. |
| Menu | A rounded card (14 px corners, 6 px padding) on `--raised` with a 1 px line and a soft shadow; items are rows with 9 px corners, `--sunk` when active. |
| Segmented control | For 2 to 5 views of the same thing: a pill track in `--track` with the selected segment raised on it in `--raised`, ink text, and a small shadow; other segments are the second ink. Segments are 38 px tall (44 px at 900 px and below) and grow to fill a row that wraps. |
| Check boxes and radios | Native elements drawn by the site (decision 0863): 16 px, a `--line-strong` rim on `--raised`, navy under the pointer; chosen, a navy fill with the site's check in the raised color (a dash when mixed, a dot for a radio); the 2 px navy focus outline; dimmed when disabled; the system's own under forced colors; the fill kept in print. A label around one keeps its 44 px touch target. |
| Tooltip | One bubble for every `title` and SVG `<title>` (decision 0863), as the header's own tooltips look and move: ink fill, raised text, small type, 4 px by 8 px padding, 6 px corners, a 2 px drop and fade over 120 ms. It shows after a mouse rests 400 ms or as the keyboard lands, moves from one element to the next, stays inside the window and over dialogs, and goes on Escape. None when its text is the element's own text shown in full, and none in a part that draws its own bubble (the seat charts, the Gantt chart). |
| Tabs | Under a 1 px rule, with a count after each label. Switching a tab redraws only the panel. |
| Side panel | 480 px from the right, with "Open full page" as a button and a close button. Any person or committee name opens it. A bill opens it only for a reader who chose "Open bills in: Preview"; there the bar also has "Always open bills as a full page", which opens the page and turns the preview off. |
| Search | Cmd-K or /, a rounded dialog (16 px corners) with grouped results (bills, votes, legislators, committees, PACs), arrow keys and Enter, and key hints in small monospace keys. Whatever a key does here is instant; the mouse keeps its motion (decision 1003). |
| Markdown editor | Every note, comment, and condition a member writes (decision 0302): Write, Preview, and Side by side where the field is 560 px or wider; a toolbar of small buttons (heading, bold, italic, strikethrough, lists, quote, link, code); Cmd or Ctrl shortcuts; Enter carries a list on; a count against the limit. Without scripts, a plain text field. Saved text is drawn from its Markdown with no raw HTML or images, headings at the small sizes, and links only to web pages, email, and Kestrel. |
| Toast | One line at the bottom in a rounded ink card with the raised color as text, names the change ("Position set to support if amended"), gone after 2.2 seconds. |
| Position mark | A small square swatch in the grade's shade, then the grade's word ("Oppose unless amended"). Support grades are navy text, oppose grades amber text, and the rest ink. Never the swatch alone. A position set before the bill's newest version adds a bordered "Review position" tag. |

**Controls.** Buttons, fields, selects, and menu buttons are 44 px tall, so any row of them lines up; the small size used inside table rows and toolbars is 36 px, and 44 px at 900 px and below, so every control is at least 44 px tall on a touch screen. A link styled as a button keeps the button's height. Every cell in a table row sits on the first line's baseline, so a bill number, a title, and a small button in one row line up. A search field needs no visible label: its placeholder and the screen-reader label name it.

**Containers.** The same kind of content sits in the same kind of container on every page:

| Content | Container |
| --- | --- |
| Running text, figures, section asides, page headers | None: on the page or its band |
| A one-line fact, an empty state, a form, a settings group | None: on the page or its band, lined up with its heading |
| A table, a list of rows | None: a ruled table at the column's width |
| A chart with its controls and legend, a filter form | On the page or its band, the controls above the chart |
| The bill text | None: the reading face on the page |
| Cards side by side in a row (your legislators), the groups of an aside beside the main column | A white card |
| A section that should stand apart | A white band across the page |

A white card is only for content beside the centered column, never for content in it (decision 0652). Never put a box inside a box. On the bill page, each group of the aside is a 22 px heading over a plain list (decision 0058 as restyled by 0447).

**Back link.** Every page below the home page starts with a small Back pill before its breadcrumbs. It returns to the previous page when that page was a Kestrel page, and goes up one breadcrumb otherwise (decision 0058).

**Long lists fold.** A list on a page that collects several kinds of content (the bill page) shows its first rows and folds the rest under one line that names the full count, such as "Show all 37 actions". The bill page shows 10 history actions, 3 votes, and 12 sponsors before folding (decision 0058).

## 5. Vote displays

A vote page answers four questions in order: did it pass and by how much, how did each party vote, where are the ayes and nays in the chamber, and who broke from their party.

**Vote page, top to bottom**

1. Header: bill number, result word, where and when ("House floor, Saturday, January 30"), and the full motion as the title. An amendment's note says which way an aye cuts ("An aye vote supported the delay").
2. Result box: the tally in 44 px serif (36 px at 900 px and below) ("57 to 40"), one sentence on the threshold ("50 ayes were needed, a majority of the 98 members elected. The motion cleared that line by 7."), the vote bar, its key, and the party table beside it.
3. Every seat: a segmented control for Chamber (seat chart), District map, and Grouped by party.
4. Broke with their party: a table of members, their vote, their party majority, and their party-break count this session.
5. Changed sides on this bill: members whose lean flipped across the bill's roll calls, with one column per roll call.
6. Full roll call: filter by All, Aye, Nay, Not voting, or Broke with party (each with a count), plus a name or district search. Rows that broke with party get a 3 px `--warn` bar at the left edge.
7. Other votes on this bill.

A voice vote gets only the header and one sentence: the chamber recorded no names.

**Vote bar.** Aye from the left in `--yea`, nay next in `--nay`, the rest `--nv`, and a 2 px ink tick at the number needed. Small bars (8 px) appear in lists; the vote page uses 14 px.

**Seat chart (Chamber view).** One dot per seat in a semicircle, grouped Democrats, independents, Republicans from left to right, then by the active color. The total and "50 for a majority" sit in the center. Color modes: Party and vote (default), Vote only, Party, Committee type, Tenure. A committee menu fades non-members to 18% so a reader can see how, say, Appropriations members voted on the floor; the legend then reads "16 of 54". A dark ring marks a party break. Committee votes use the same chart with only that committee's members, in a single row up to 12 seats.

**District map.** The chamber's real district shapes (state shapes for the U.S. Senate), drawn as on the dashboards. Each shape is shaded by its seats in the seat chart's colors. A multi-member district whose seats split, and a state whose two senators voted apart, is hatched in its two largest groups. Hover lists each member, party and vote. A click opens the member, or lists the members of a multi-member district (decision 0305). A not-voting seat is drawn as thin lines in its party color. The note under the map names each district no cast is placed on, and why: vacant on the vote date, a delegate's seat, or no vote on record (decision 0311). Under the map, in a closed disclosure, is the tile grid: equal tiles placed roughly where each district sits, so dense city districts stay readable. A multi-member district splits its tile into one part per seat. The tile grid is the keyboard path to every seat, and it is the whole view when the map cannot load. Modes: Party and vote, Vote only, Party only. The legend column also gives districts with at least one aye and split districts. Seats not on a committee show as empty paper on committee votes.

**Geographic map (dashboards).** The national and district map of technical spec section 7, drawn with MapLibre GL. A segmented control picks States or Districts. Next to it, one menu picks the mode, or the layer (Congress, State senate, State house) and its overlay. One line of plain words under the control says what the mode counts. The basemap is muted: land in `--paper`, water and roads one step darker, place names in the muted ink color, and a dark version for the dark theme. Shading uses `--s1` to `--s4` with a stepped legend that names each bin's range. Party overlays use `--dem`, `--rep`, and `--ind`. Selecting a state or district opens the side panel, which holds the figures as links, the members, and the as-of line. Changing a mode redraws only the map and its legend, and the view stays where the reader left it. The table below the map is always present. A count mode that a rate makes comparable has a segmented switch, Count and Per seat (bills introduced, bills acted on in the last seven days, actions a week) or Count and Share (bills enacted); each opens on its rate (decision 0180). The legislator score overlay has an Absolute and Relative switch: Absolute is four fixed steps of 0 to 100%, Relative is four steps that each hold about a quarter of the districts shown, and a score opens Relative when Absolute would put 75% or more of its districts in one step. Its legend gives each step's real range and the lowest and highest score shaded. Both choices stay in the address. A score has the session it describes in the side panel's as-of line: the votes session for party unity and missed votes, the bills session for the sponsorship scores (decision 0266). A map with no figure for the score shaded says why, in plain words: in the district panel in place of the figure, and in a list under the legend that names each such chamber.

**Seat bar.** A chamber's seats by party as one stacked horizontal bar, 14 px tall, parties in the order the makeup lists them, in `--dem`, `--rep`, and `--ind`, with a 2 px ink mark at half the seats filled. Under it, each party's name, count, and share of the seats filled; the count and share link to the members. The bar is for the eye only; the line under it, or the table beside it, carries the numbers. It appears in the dashboards' Seats by party table, the Chamber makeup panel, the map's state panel, and the district map page.

**Grouped by party.** One row of squares per party, aye first, as a quick count check.

In every view, hovering a seat names the member, district, and vote, and clicking opens the member in the side panel. The interface always says Aye and Nay.

## 6. Chamber makeup

The same seat chart describes the legislature itself, not only a single vote, so a reader can see who holds power and where.

On a chamber's makeup, the total in the center is the chamber's voting seats, not the number of members sitting, with "N for a majority" under it. A vacant seat is an empty dashed dot, counted as "Vacant" in the legend, so the seats always add up to the total. Members without a floor vote (the U.S. House's delegates and resident commissioner, the Maine House's tribal representatives) are not dots: they are listed under the chart as "Delegates (non-voting)", by name, party, and district, and never count toward the total, the majority, or which party controls the chamber. A chamber whose total is not recorded shows the members sitting over "seats filled" and no majority line (decision 0263).

| Where | Default | Controls |
| --- | --- | --- |
| People index (`/people`), "Makeup of the legislature" | House, colored by party | House or Senate; color by Party, Committee type, Tenure, or Party unity; highlight one committee |
| Committee page, "Members in the chamber" | That committee highlighted, colored by party, chair ringed | None; the legend reads "5 of 58 Democrats" |
| Vote page, Chamber view | Party and vote | Section 5 |

| Color mode | Groups (in legend order) |
| --- | --- |
| Party | Democrats, independents, Republicans |
| Committee type | Sits on Rules; sits on a fiscal committee; policy committees only; no committee seat |
| Tenure | In first term; 3 to 8 years; 9 years or more |
| Party unity | Below 85%; 85% to 92%; 93% or higher |

Ordered groups use the `--s1` to `--s4` scale; categories use party colors or navy, amber, and pale blue. Each legend row shows its count, and the chart never needs the legend to be read for party, because party always sits left to right in the same order.

## 7. Workspace

The workspace is a two-column screen: a 256 px folder tree on the left and the chosen folder's view on the right. A person can belong to several workspaces and switches between them from the top of the tree. The top bar's shared parts ("Kestrel", Search, the bell, Ask Kestrel, the avatar) sit at the same place on every page, public or signed in (owner, 2026-12-25; decision 0941). At desktop widths (901 px and up) the view's own left edge is the line where "Kestrel" starts, and the tree's rule stands one gutter (28 px) to the left of it (owner's decision, decision 0931). That line is the public header's side margin. Where that margin is narrower than 256 px, the view starts under the bar's first link instead, 256 px or more from the window's edge. The tree fills the 228 px left of its rule, its labels and counts never cut off; the view ends on the bar's right edge, with the footer, the loading skeletons and the side panel inside it. The account pages and the workspace picker, which have no tree, start where "Kestrel" starts at every width. Public pages and the folder sheet at 900 px and below keep their frame.

**Folder tree, top to bottom**

- Workspace menu: the workspace name in 18 px serif with the role and plan under it. The menu lists every workspace with role and bill count, then pending invitations (with a navy dot), then "Create a workspace".
- Dashboard, All tracked bills, Recently viewed, Followed legislators, and Amendment drafts, then the groups Clients (firm workspaces only) and Lists, then Tools (Topic comparison, Reports, and the lobbying pages) and Manage (Alerts, Members and settings). Alerts is one row (decision 0927): the member's own alerts, whose page links to the alert history; Slack is a tab of Members and settings and Ask Kestrel is in the top bar. Each folder shows a count and a yellow dot when it holds new activity. The alert bell's panel is a plain list: each alert is the workspace, the bill number with exactly what changed in the alert email's words (where the bill moved and from where, the motion with its Aye and Nay totals, the hearing's committee, time, and room, the sponsor's name, the text version), a one-line title ending in an ellipsis, and when Kestrel detected it with the time of day in the legislature's zone, after the legislature's own date when that was another day ("Action Dec 4, 2026 · Detected Dec 7, 2026, 3:42 PM EST"; decision 0654); an alert newer than the last open carries the same yellow dot before its date, never a filled yellow row (decision 0650).
- "New list" at the bottom for editors and admins. When the workspace has clients, "New list" offers "List for": the workspace or one of its clients.

**Toolbar.** Breadcrumb (workspace / folder), title, "N bills, N new actions since you last looked", then Mark all as seen, Share (with up to 3 member initials), and Export. Below: the view switch and the chamber and sort menus, then one line with Find, Filters, and Clear filters (decision 0927). Filters opens Position, Owner, Review, and Client in place; it is open while one of them is on, and says how many. On a list that already has bills, Add bills by number is one line until opened.

| View | What it shows |
| --- | --- |
| Activity | Events grouped under serif day headings, newest first: new dot, bill number, plain event text, title, position, client. A vote event opens the vote. One bill's sponsors added or removed on one day are one row that names three and counts the rest, with every name one click away (decision 0927). |
| Table | Bill (with its legislature under it when the table mixes legislatures, decision 0927), title, stage pips, sponsor, last action, position (an inline select of the nine grades for editors, a position mark for others, and the "Review position" tag when due), client |
| Board | Four columns by stage, each a 2 px ink rule over cards with bill number, date, title, position, and owner |
| Timeline | A Gantt of the session: committee, floor, and second-chamber bars in the `--s2` to `--s4` scale, a diamond per hearing, a thin ink tick per recorded vote, a 2 px ink "Today" line, and dashed cutoff lines |

**Your alerts tab.** A member's own alerts, in this order: Topic alerts, Lists, Bills, and Followed legislators. Topic alerts (decision 0653) open on one sentence box with its button on the same row and three example sentences under it that fill the box when chosen. Reading the sentence shows what Kestrel took from it as fields the member can change: the keywords with one line on how matching works, "Also search bill text", the jurisdictions in the themed multi-choice menu (a click, Enter, or Space ticks one; passing a state with the keyboard never adds it) with the chosen ones as removable chips under it, the activity and delivery check boxes in columns, and, under them, how many bills would have alerted in the last 7 days with up to five of them linked. Saved topic alerts are plain rows, not cards: the member's own sentence while it still says what the alert does (after an edit that contradicts it, the keywords instead), then one note line with the keywords and what the alert watches and how, and Edit, Turn off or Turn on, and Remove as text buttons on the right; Remove asks once in place. When the editor closes, the saved row (or the sentence box) comes back into view and takes focus (K-638). Rows in every section sit in the column with no side inset (decision 0652).

**Share dialog** (640 px, from the Share button)

- Invite by email: an address field that takes several addresses, a role menu where each role has one line of help, a client-folder menu that appears only for Client guest, an optional note, and "Send invitations". Errors appear in `--bad` under the form and name the bad addresses.
- People with access: initials, name, email, and a role menu with a remove button. Your own row says "(you)" and has no controls.
- Waiting for a reply: each pending address with role, date, "Expires in 14 days", and Resend and Revoke.
- Domain joining checkbox for admins, then one note on how accounts and multiple workspaces work.
- Viewers see the same dialog without controls and a line saying only admins can invite.

**Invitation page.** A single 720 px card: who invited you and when, "Join [workspace] on Kestrel", the role in plain words, the inviter's note as a quote, bill count, plan, the email you will join as, and Accept and join or Decline.

**Viewer state.** A one-line note under the toolbar names who to ask for edit access, and positions and assignees render as plain text.

**Position editor** (bill page aside, under "Positions"; K-88, decisions 0141 and 0143). One block per holder: the workspace or a client, each named with the lists that track the bill for it. Editors see the position mark, "Mark reviewed" when the review tag shows, and "Edit position", which opens a form: the grade menu (each grade with one line of help), Reason (one line, 280 characters), Condition and Amendment draft (only for support if amended and oppose unless amended; the draft menu lists the drafts on this bill), Tags (comma separated, up to 12), Notes, and Save position. Condition and Notes show "(Up to 2,000 characters)" and use the Markdown editor (section 4). Text over a limit is never cut: the form keeps what was typed and says under that field, for example, "Condition can be up to 2,000 characters. Shorten it and save again." Below the blocks, editors get "Add a position" with a "Position for" menu: the workspace or any of its clients that has no position on the bill yet, whether or not a list for that client tracks it. The toast says "Position set to <grade>". Viewers and client guests see the same facts without controls: the mark, the reason, the condition and notes drawn from their Markdown, the draft's title, tags, and "Set <date> by <name>". A client guest sees only their own client's position, and its draft's title and link only when that draft is shared with them.

## 8. Amendment drafting screen

The drafting screen puts the editable text and the redline side by side, so a person sees the amendment take shape as they type.

1. Header: bill number, "Amends the first substitute. For [client]. Last edited by [name], [time].", the draft title, a status menu (Drafting, In review, Shared with client, Sent to a member's office), and Export (amendment form as Word, redline for the client as PDF).
2. Two equal columns. Left, "Edit the bill text": one serif text area per section, labelled "Sec. 1." with "Undo changes to this section", and a live change count in the section heading. Right, "Redline": the same sections in 17 px serif, inserted words underlined and removed words struck through and muted.
3. Below, a main column and an aside. Main, "Amendment language": numbered strike-and-insert lines in serif, a Copy button, and the effect-statement field, with a note that the lines are written from the edits. Aside: "Who could offer it" (members who changed sides, with the reason in one muted line, then the prime sponsor) and Comments with an add field.

The redline and the language redraw on every keystroke without moving the cursor or the scroll position.

## 9. Public site

The public site has its own navigation in the sticky header of section 4: Home; the Legislators group (Your legislators, People); the Law group with its `/law` overview (Bills, Floor votes, Hearings, Executive orders, Statutes, Rules, Lobbying); the Explore group (Dashboards, Connections, Civic tools); and For organizations (decision 0789; Rules added by K-941, decision 0842; Lobbying by K-939, moved from Explore to Law by K-956, decision 0858; technical spec sections 7 and 17 add the dashboards and civic pages). Below 1240 px the same pages sit in the Menu under the same group headings (decision 0120). It also has a quiet navy "Sign in" link ("Workspace", linking to the workspace app, when the reader is signed in; decisions 0078 and 0447); the workspace app shows "Public site" in the same spot. Both share the frame, type, and components above.

| Page | Content, top to bottom |
| --- | --- |
| Home | National (decision 0857). A full-window dark map of the United States where the 2026 sessions' bill actions fill each state day by day and the country is complete on the last one, with a Pause button. Then the address field beside the hearings you can speak at in the next 7 days, and bill actions this week. Then one bill, SB 6228 of Washington, from dated snapshots: its links to laws, votes and members, drawn as the reader scrolls; its versions compared; a live notable floor vote; where the session's bills stopped; and one member's votes. Then recent floor votes and the band for organizations. Each list names the legislature of each row. The skeleton has the dark opening. |
| Your legislators | "Legislative District 15", then three equal columns (two representatives, one senator): role, name in 24 px serif, party and years in office, committees, three recent votes with marks, Email and Call the office. Then a table of every roll call with one column per legislator. |
| Bill | What it does (20 px serif summary), the plain-English summary (the stored machine-written summary of the newest version that has one, naming that version, labelled "Machine-written", with its as-of time and source; left out when there is none, decision 0064; a segmented control above it picks One sentence, Plain English, 100 words, or Legal detail, each from the same version, decision 0072), Ask AI under it (answers from the reader's own model for a chosen task, audience, length, format, and language, loaded after the page with a fixed-height placeholder; also on the text page and the workspace bill page, decision 0682), where it stands (stage path plus one plain sentence including the next hearing), how your legislators voted (or the address field), history, the text versions with links to the official text, and votes. The full text (one version at a time, with a switch between versions, and that version's own plain-English summary above it when one is stored) and what changed between versions (the stored diffs) are on the bill's own text page, `/bills/<state>/<session>/<bill>/text` (decision 0058). Aside: Have your say (I support it, I oppose it, Other, optional note, Open official comment form), the public hearing with Sign up to testify, and Sponsors (decision 0078). Where this policy spread (K-58, decision 0069): when the bill has machine-matched bills in other legislatures, a table of the bill and those bills in the order they were introduced, each linked, with a sentence naming the first legislature and its date, and a "Compare with similar bills" button. |
| Compare | `/compare?bills=<id>,...` (K-58, decision 0069): 2 to 6 bills side by side. At a glance (legislature, session, stage, sponsors, introduced, last action, each bill linked), How they differ (the stored synthesis, labelled "AI-generated" with its model and date; a signed-in reader may ask for one, a signed-out reader is asked to sign in), Summaries (the stored plain and detailed summaries, part by part), What each bill does section by section (sections that share key words on one row), and Add a similar bill (matched bills from legislatures not yet in the comparison). Every panel carries its as-of time and source. |
| Hearings | One section per day, a table of time, committee, bill, and a Sign up to testify button. |
| Executive orders | `/executive-orders`: filters for who issued it (the President or a state), status (In effect, Rescinded, Superseded, Expired), and the date signed; a sort menu; a table of number, title, issuer, date signed, and status in plain text with the source's own words under it; a pager and the source line. A covered jurisdiction with no orders says so. Each order's page, `/executive-orders/<state>/<number>`, shows its facts, the source's notes, the full text as read from the official copy, and a link to that copy (decision 0071). Each legislature's dashboard links to its orders. |
| Civic tools | The legislature, then each part as a full-width section with a head over a box, as on the home page (decision 0205): contact your legislators, testify or comment on a bill (with the hearings in the next 7 days), voting links, how a bill becomes law (the stages), and the session deadlines table. |
| For organizations | A full-width Senate roll call, seat by seat, on a dark band, then sections in the normal page frame (decision 0857): one bill followed through a workspace in steps tied to the scroll; the amendment editor on a real section of law; For law firms, six built features each with the plan it starts on, and a link to the codes (decision 0777); the MCP server; the plans in three columns at monthly and yearly prices with Enterprise below and a table of what each includes (decision 0856); questions; and Create an account before Sign in (decision 0078). |

Public pages never show positions, clients, drafts, or anything else from a workspace.

## 10. Writing, motion, keyboard, and accessibility

**Writing.** Plain, short, literal words in sentence case. Buttons say what happens ("Send invitations", "Accept and join", "Mark all as seen"), and the toast repeats that verb ("Invitation sent to 2 people"). Empty states say what to do next. Errors name the exact problem ("Check this address: bad-address.").

**Say it once.** Each fact appears once in a view. A caption, subtitle, help line, or empty state never restates its heading, label, or the data beside it: under "Votes" there is no "Votes cast on this bill"; a heading needs no caption at all unless the caption adds a fact the heading cannot (a source, an as-of time, a count, a rule such as "50 for a majority"); a button needs no help text that repeats its label; a legend does not repeat a label already on the chart; and a page header does not repeat the navigation item that led to it in a longer sentence. Cut filler such as "Here you can see", "Below is a list of", or "This section shows". When in doubt, delete the line and see whether anything was lost.

| Say | Not |
| --- | --- |
| Aye, Nay | Yes, No, Yea |
| Broke with party | Defected, crossed over |
| Changed sides | Flip-flopped |
| Not adopted (amendment), Failed (motion) | Rejected, Killed |
| New since you last looked | Unread, Fresh |
| Client guest | External user |

**Stable layout.** Choosing, hovering, or focusing a control never moves anything else on the page, and a check box keeps its place and size ticked, focused, and hovered, its focus ring whole (decision 0912). A word never breaks inside itself: a column is as wide as its longest word, a long title shows three lines with the rest in its tooltip, and a session such as "2025-2026" stays on one line. A select keeps one width whatever option is chosen; a segmented control, tab, or navigation item looks selected by its color, its fill, or a rule, never by a change in weight or size, except the header's current link, which turns 600 inside a width already held for its bold label (decision 0447); a menu, bubble, or toast opens over the page and pushes nothing down; and a count or label that updates in place keeps its space (tabular figures for numbers). A page may change its layout only when the reader asks for different content, such as a new filter result. Opening or closing a menu, select, dialog, or the side panel never scrolls the page, never changes the page's width (the scrollbar's space is always reserved), and puts focus back without moving the view. A dialog keeps one width while its contents change, such as search results arriving, and grows only downward from a fixed top. A menu opens below its button when it fits and above it when there is more room there, its height capped to the room, so every option is on screen without the page moving; its list keeps one width while the reader moves through it, and scrolls inside itself, never the page. A button never moves, grows, or changes its words when it is pressed: what it opens is a card, a menu, or a dialog over the page, and a control beside a title never depends on the title's length (decision 0931).

**Asking first.** An action that deletes something, or that the reader cannot undo in one press, asks in one dialog in the middle of the screen at every width (`ConfirmDialog`): the question as its title, what will be lost under it, Cancel first with the focus on it, and the action last in ink. Escape, Cancel, and a click outside send nothing and give focus back to the button. An action with an Undo, or that one press reverses (Unfollow, Archive), does not ask (decision 0931).

**Loading in place.** A choice that loads the same page with other content keeps the reader's place and loads only that content: the old content stays, dimmed after 150 ms, with the spinner beside the control used, and the new content fades in (`ListPanel`, `NavArea`, `InPlace`). A part with nothing to keep shows a skeleton in the part's own shape and padding. No page shows a loading sentence or box of its own (decision 0931), except work that can take many seconds, a topic's counts and comparing the law: it names what is being read, in the place of its skeleton's blocks or in a small card at the foot of the window, moves nothing, and says why it is slow. A phone that can vibrate taps when it ends (decision 0950).

**Motion.** CSS only, except the demos on the home page and For organizations (decision 0857), the phone footer's 200 ms slide (decision 0855), and the Timeline chart's drag inertia and its 220 ms glide to Fit, Today, or a scale (decision 0520), which also stop under reduced motion. Menus fade and drop 4 px in 120 ms; the side panel slides in over 200 ms; hover states change color in 120 ms. A section may rise 20 px and fade in as it scrolls into view (`.k-rise`), only where the browser ties animation to scrolling (`@supports (animation-timeline: view())`), and never under reduced motion (the site-wide `prefers-reduced-motion: reduce` rule stops every animation); elsewhere it simply shows. A part that opens in place at the reader's request (the topic alert editor, its preview's answer) unfolds on the reveal's 220 ms fade and 3 px rise as its height grows, so what is under it slides; it folds away the same way before focus moves (decision 0912). The workspace's bulk bar fades and rises 8 px in and out. Nothing animates on page load outside those two pages. With reduced motion turned on, all motion stops.

**Keyboard.** Cmd-K or / opens search (inside the Markdown editor Cmd-K makes a link instead, decision 0302); J and K move through rows; Enter opens the focused row the way a click does (a bill as its full page, or in the side panel for a reader who chose the preview), and Cmd-Enter or Ctrl-Enter opens its full page in a new tab; G then W goes to the workspace, G then T to Today, G then V to Votes, G then H to the public home; Esc closes menus, dialogs, and the side panel.

**Accessibility.** Text contrast at least 4.5 to 1 in both themes; every seat, tile, and chart has a text label; color is never the only signal (vote marks pair a shape with a word, results are words, party suffixes are letters); focus rings are a 2 px navy outline on every control, kept on the pill fields alongside their navy rim; every control is at least 44 px tall at 900 px and below.

**Review checklist**

- [ ] No pattern from section 2 appears on the page.
- [ ] Yellow appears only on items that are new since the person last looked.
- [ ] Every count on a vote page can be traced to named members.
- [ ] Changing a filter, tab, state, or color mode redraws only its panel.
- [ ] The page reads correctly in dark mode and at 375 px wide.
- [ ] The page uses one of the three widths and only the spacing scale (section 4); no inline layout style.
- [ ] Every list that can pass one screen has a pager, and no list stops without saying so.
- [ ] Every control works with the keyboard alone.

## 11. Insight screens

These screens show the technical spec's section 18 features. Each follows the frame, components, and writing rules above, and each panel shows its as-of time and source.

| Screen or panel | Where | Content and rules |
| --- | --- | --- |
| Cutoff line | Bill page "Where it stands", workspace table and timeline | One sentence: "Must pass the House by Friday, February 14 (6 days)". Past a missed cutoff: "Likely dead under the February 14 cutoff", with the exemption note in muted text. Days left use `--warn` at 3 or fewer. |
| Who signed in | Hearing item and bill page | A table of organizations by position (Support, Oppose, Other) and mode, then one line of counts for individuals ("41 people supported it, 12 opposed it"). Never a person's name. |
| Fiscal note | Bill page and text page | Agency, then a small table of cost by biennium and fund, FTEs, and local impact, with a link to the OFM note. "Not parsed" with the link when parsing failed. |
| Law as amended | Bill text page, per section | Three tabs: Current law, As amended, Redline. The redline uses the drafting screen's marks (inserted words underlined, removed words struck through and muted). |
| Client conflicts | `/w/[ws]/conflicts`, a mark on the item and the client page | Each row: bill, the two clients, their positions, why it is a conflict ("Companion bill", "Same bill"), and Acknowledge for admins. The mark on an item is a word ("Conflict"), never only a color. |
| Lobbying log | `/w/[ws]/lobbying` | A table of entries (date, member or office, bill, client, expense) with Add entry, then "Report for [period]" with the state's field names and Export CSV and Print. A line under the heading says the user files the report with the state. |
| Coalition map | `/w/[ws]/coalitions` | A table, not a network graph: organization, bills on the same side, bills on the other side, and agreement as a percentage, sorted by bills in common. Fewer than 20 bills behind a row shows the bills instead of the percentage. |
| Fiscal roll-up | Workspace insights, client page | A table by biennium and fund with totals; "Not parsed" bills are counted on their own line. |
| Money next to votes | Member profile, vote page | A table: PAC, linked organization, amount, date, and the member's vote (Aye or Nay). The footnote "Shows giving, not cause" sits under the table. |
| After enactment | Bill page, once enacted | A list of dates: effective, expires, and vetoed sections, each with its section number. Vetoed sections are struck through on the enrolled text. |
| How to weigh in | Bill page aside, above Have your say | The next hearing, "Sign-in closes in 2 hours" (or the time it closed), your legislators on that committee, and the official Sign up to testify and comment links. With no hearing scheduled: "No hearing scheduled". |
| My legislators' record | `/reps`, signed in | One row per bill the person follows, one column per legislator, Aye or Nay in each cell, with a note that only the person can see it. |
| Cited summary | Bill page and text page | Each sentence ends with a small line reference ("Sec. 2, lines 4–9") that opens the text at those lines. A Spanish switch sits beside "Machine-written" where a Spanish version is stored. |
| Ask AI | Bill page, workspace bill page, text page | Task, Audience, Length, and Format menus and a Language segmented control, the chosen task's and audience's help under them, then the saved answer ("Machine-written.", the model, source line, and Answer details with View prompt) or the prompt to sign in, add a model, or Generate. Vote outlook carries a neutral "Not a forecast" badge, its disclaimer, and its facts. Fixed heights until an answer arrives (decision 0682). |

Support and oppose use navy and amber everywhere (AGENTS.md section 8), never party colors.
