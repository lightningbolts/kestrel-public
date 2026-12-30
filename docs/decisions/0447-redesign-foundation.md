# 0447 The redesign's shared look: tokens, type, controls, header, and footer

- Date: 2026-12-02
- Task: K-377. Revises the look set by decisions 0040, 0041, 0047, 0081, 0083, 0120, 0130, 0143,
  0205, and 0394 where this file says so; every meaning they fix stays.

## Context

The owner approved a mockup of the whole site (the boards for Home, Bills, Bill, Person, Vote,
Hearings, the State dashboard, Civic tools, the workspace views, and Search and menus, each in light
and dark). It keeps every route, query, panel, control, and meaning, and changes the look: fewer
borders, sections told apart by space and a white band, larger serif titles, pill controls, a sticky
translucent header, and a dark theme in which every color has one counterpart. K-377 builds the
shared parts every page uses; K-378 to K-383 build each page's own layout on them.

The board for a search of the bill text itself (TextSearch) is a proposal, not part of the approved
look. It needs an index of 837,532 stored versions (28 GB of text in R2, not in the database), and
the owner has not chosen between indexing every version or only each bill's newest one, nor
accepted the storage either costs. Nothing in K-377 builds toward it.

The stylesheet was one 1,755-line file. Six page tasks restyling it at once would collide in it.

## Decision

1. **The stylesheet is split by area.** `app/globals.css` keeps the tokens and base rules;
   `app/styles/{people,votes,bills,workspace,controls,home,dashboards,utilities}.css` hold each
   area's rules, imported by the root layout right after `globals.css` in the old file's order, with
   the spacing utilities last so they still win. The split moved rules only: a script compared the
   old file with the new files statement by statement (1,125 statements before and after, none added
   or dropped, every comment kept) and listed every pair whose order the move reversed that could
   change which rule wins; those were kept together in `globals.css` or checked by hand. Tests read
   the stylesheet through `test/k377-css.ts`, which joins the files in import order.
2. **Tokens.** Light keeps every value the mockup also uses and adds the second ink `--ink-2`
   (#3A4556), the hover navy `--navy-hover` (#12263F), the segment track `--track` (#E9E6E0), pale
   party fills (`--dem-pale`, `--rep-pale`, `--ind-pale`), the broke-with-party row tint
   `--broke-bg`, the focus ring, the header's translucent color and hairline, and three shadows. The
   new-activity mark `--hl` becomes #FFF0A8, drawn with a 2 px ring of itself. The strong oppose
   shade `--pos-o3` becomes the mockup's #8A3A06 (from #7C2D12). Dark takes each value from the
   mockup's one-to-one dark map (surfaces, lines, inks, navy and its ramp, the new mark, parties with
   their text and pale shades, amber and the oppose grades, the ring, the header, and shadows).
   Dark keeps today's values for the tokens the mockup never shows: `--ok`, `--bad`, `--warn`,
   `--faint`, `--nay`, `--hl-edge`, and the map's `--map-*`; each still passes. The browser bar's
   dark color follows the new page color (#14181E).
3. **Three dark values are lifted, minimally, to keep contrast.** The mockup's two palest dark scale
   steps, #263A52 and #34506F, are 1.47 and 2.05 to 1 on `--surface`, under the 3 to 1 every dark
   step must keep (decision 0394). They become #456A96 (3.05) and #4E79A7 (3.76) in the same hue, so
   the four steps still rise (3.05, 3.76, 4.54, 7.98). The mockup's dark conditional oppose shade
   #8C5C2C is 2.997 to 1; it becomes #8D5D2C (3.04).
4. **Type.** One scale of named sizes: title 56 px (36 at 900 px and below, line height 1.06,
   letter spacing -0.02em), section 36 (28), sub-section 22, big figure 44 (36), lede 18 (17) in the
   second ink, body 15, rows 14.5, small 13.5, and 14 px control text. The old 17 px sub-section
   users (summaries, a day's heading, the workspace name, plan names) take the lede size. Source
   Serif 4 for headings and figures, DM Sans for the rest, JetBrains Mono only for bill numbers and
   key hints, tabular figures everywhere.
5. **Controls.** Buttons are pills: primary navy, plain as a ghost with a rim that turns navy.
   Fields and selects are 44 px pills; a native select draws the site's chevron in each theme's ink.
   The segmented control is a pill track with the selected segment raised on it, in place of the
   inverted ink segment. Menus are rounded cards with rounded rows, the toast a rounded ink card,
   dialogs rounded with a deeper shadow, key hints small monospace keys. Every control is 44 px tall
   at 900 px and below. Existing class names are restyled, not renamed; the mockup's own class names
   (`.k-btn`, `.k-ghost`, `.k-quiet`, `.k-tbl`, `.k-seg`, `.k-input`, `.k-select`, `.k-mbtn`,
   `.kc-menu`, `.k-mi`, `.k-check`, `.k-stat`, `.k-toast`, `.k-head`, `.k-src`, `.k-h1` to `.k-h3`,
   `.k-lede`, `.k-wrap`, `.k-sec`, `.k-band`, `.k-new`, `.k-rise`) are defined on the same tokens
   for the page tasks.
6. **Focus stays a 2 px navy outline.** The mockup drops the outline on a focused field and shows
   only a navy rim and a faint ring (15% navy). The site keeps the outline on every control and adds
   the navy rim, so focus is never shown by a faint ring alone.
7. **Frame.** Max width 1,240 px, gutters 28 px (16 at 900 px and below), 80 px between bands (48),
   and a white band class (`.band`, `--raised`). The header is sticky, 56 px, the page color at 88%
   (86% in dark) over a blur with a hairline; the brand in Source Serif 4; links at 14 px, the
   current one navy at weight 600; the Search pill with its `/` hint, which hides at 900 px and
   below; Sign in as a quiet navy link. The links move behind the Menu below 1120 px, where the
   mockup moves them, not 640 px (decision 0120's width): eight links no longer fit beside the pill
   at 14 px with the new gaps. The Menu is a rounded card. The footer is the mockup's quiet band and
   keeps every link and line it has today.
8. **The bold current link holds its width.** Section 10's stable layout rule forbids a weight
   change on a selected item, because it moves the items beside it. The header's current link turns
   600 as the mockup shows, and each header link carries an invisible bold copy of its label
   (`data-label` from `NavLink`, drawn by `::after` with no height), so every link is always as wide
   as its bold self and nothing moves. `test/stable-layout` allows that one rule and checks the
   reserved width.
9. **Motion.** CSS only: `.k-rise` lifts a section 20 px and fades it in as it scrolls into view,
   only inside `@supports (animation-timeline: view())`, and never under reduced motion: the
   site-wide `prefers-reduced-motion: reduce` rule (`animation: none !important`) stops it, so it
   runs only under no-preference. The brief asked for the `@supports` block inside a
   `no-preference` media block; `make check` refuses nested conditional blocks (a lost `}` has
   pulled rules into a media block before), so the two conditions are applied separately with the
   same effect.

## Consequence

- Every page takes the new tokens, type, controls, header, and footer at once; page layouts (bands,
  tables without boxes, figures) arrive with K-378 to K-383, so until then pages mix the new
  controls with their current boxes.
- `test/k377-tokens.test.ts` computes, from `globals.css`, 4.5 to 1 for every text color in use on
  every surface and 3 to 1 for every meaning mark on `--surface`, in light, dark by the device
  setting, and dark by the switch; checks that the two dark blocks are identical; and checks that the
  new mark (`--hl`, with its rim `--hl-edge`) is the only yellow token.
- The light pale steps (`--s1`, `--s2`, `--pos-o1`, `--pos-n`, `--nv`, `--nay`, the pale party
  fills) stay under 3 to 1 on `--surface`, as before this change; they always sit beside a word, a
  legend, or an outline.
- In dark, the mockup's strong oppose shade (`--pos-o3`, #CC8C4C, 6.04 to 1 on `--surface`) stands
  out less than plain oppose (`--pos-o2`, #EBA457, 8.12 to 1), where decision 0143 has the strong
  grade stand out most. The values follow the approved mockup; the word always shows with the
  swatch. Whether to reorder the dark oppose shades is a question for the owner.
- `lib/seats.ts` still mixes its pale party fills from the party color; the vote pages' task can
  move it to the new `--dem-pale`, `--rep-pale`, and `--ind-pale` tokens.
- The design spec's sections 1 to 4, the header and motion rules, and the dark mode description are
  rewritten for this look.
