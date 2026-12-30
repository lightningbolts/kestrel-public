# 0719 A law page sends one page of parts, not the whole code three times

- Date: 2026-12-10
- Task: K-755
- Builds on: decision 0603 (the four views), decision 0632 (the phone outline), decision 0642
  (the web loads parts on demand), and AGENTS.md rules 24, 25, and section 8.

## Context

On 2026-12-10 the code pages that loaded were far too heavy. `/law/me` (2,642 top-level parts)
sent 6.9 MB of HTML and used 4.5 s of Worker CPU; `/law/dc` (1,265 parts) sent 4.5 MB; title
pages such as `/law/mi/MI-324`, `/law/ia/IA-524`, `/law/ne/NE-44`, and `/law/md/MD-Bev.` sent
4.9 to 7.6 MB.

The same rows were sent more than once. At the root the treemap drew one `<rect>` per part, the
"List every title" table drew one row per part, and the phone-only outline drew one `<li>` per
part. At a title the treemap, the under-20 table, and the phone outline repeated the children.
Because server components' output is serialized into the React Server Components payload, the
data was sent a second time there: about 4.5 MB of `/law/me`'s 6.9 MB was that payload. The
treemap also ran `squarify` over every part, and its `slice` per row makes that pass quadratic.

## Decision

1. **One page of listed parts, keyset style.** `LAW_LIST_ROWS` (200) is the rows one outline level
   or the "List every …" table draws. The page reads the level once, then `listedPage` takes the
   rows after the `?parts=` cite and returns a link to the next page. The page link keeps the
   chosen view, session, and "My bills". A missing or stale cursor starts at the first page, so an
   old link never shows an empty page. Every part is reachable by following the links with scripts
   off; the cached `/api/statutes/[state]/children` route is unchanged and is not needed for this.
2. **A nested outline level is capped too.** An outline row with more than `LAW_LIST_ROWS` children
   draws one page and a "More parts of …" link to that part's own Outline page, where its level
   starts again. The 700-node subtree read is unchanged; it is no longer serialized whole.
3. **The tree map and icicle draw at most `LAW_TREEMAP_BLOCKS` (200) blocks.** A larger level draws
   the largest by section count (or by children while counts are unfilled) and one "N more parts"
   block linking to the list. The under-20 table under a map is capped to the same blocks and
   stays beside the drawing, so a desktop whose chart has fewer than 20 bills still has its table
   (AGENTS.md section 8). No color, chart effect, or rule changes: the under-20 note still says why
   every block shares one color.
4. **A desktop keeps the table; a phone gets the outline, each paged.** With no chosen view the
   page renders the wide drawing and the table it needs in `.law-wide-only`, and the Outline in
   `.law-phone-only`, so a phone opens on the readable outline and a desktop on the treemap from
   the same address (decision 0632). The desktop's table is the root's "List every …" table or the
   title page's under-20 table, capped at `LAW_LIST_ROWS` and `LAW_TREEMAP_BLOCKS`, with its own
   next-page link. The phone's copy is the same paged outline: `LAW_LIST_ROWS` rows at the level,
   the "More parts of …" and next-page links, and each row links its part at the part's own
   address, so opening part after part keeps the responsive default. A part's page is named at most
   three times in this default: its map block, its desktop table row, and its phone outline row
   (the row's `#bills` link points inside that same page). An explicit `?view=` behaves as before
   and keeps a single view. An explicit view still wins at every width.
5. **The client receives only the fields it draws.** The web view's nodes are built by `webNode`
   (`cite`, `level`, `parent`, `heading`, `sectionCount`, `bills`, `href`, `children`) and its
   bills by the five fields the canvas links; no `ChildNode` or `SubTreeNode` row crosses into the
   client component.
6. **No new data read.** The existing `statuteChildren`, `statuteSubtree`, and `statuteBills`
   queries are unchanged. Paging is over the rows the page already read, so this adds no SQL and
   changes no index or cache key.

## Consequence

- A root or title page with thousands of parts is a few hundred kilobytes of HTML and one small
  `squarify` pass instead of tens of thousands of blocks and rows. The RSC payload carries the
  same one page.
- Every part stays reachable without JavaScript: the list and the outline page forward by cite,
  and a part not drawn on the map is named by the "N more parts" block and the list.
- A desktop keeps the table its chart needs and a phone keeps the outline the 2026-12-06 audit
  asked for (finding 6): with no chosen view the phone opens on one page of outline rows, and the
  desktop opens on the treemap with the "List every …" or under-20 table beside it. Both are
  paged, so a part is named at most three times. The K-604 expectation is the original one, which
  reads the `responsive` and `phoneOutline` markup; K-755 restores it and the outline it sends is
  paged.
- The "List every" summary still names the full count; the pager says which rows of it are shown
  ("Chapters 1 to 200 of 2,642.") and links to the next page.
