# 0906 One searching state for every list, and an opening bill chosen by its map

- Date: 2026-12-23
- Task: K-1035

## Context

Seven public filter forms and the workspace folder dimmed their old rows while a search or a filter
loaded, and showed nothing else. The owner wants the animated state global search has. Each form set
the busy marker by hand, so each new one could miss it.

`/connections` with no record opened on two names. The pick (K-1012) counted every related bill of the
bill's own state, but the map draws only those at a similarity of 0.5 or more. The note under the map
counted similar bills around a neighbor too, so it named five while the opening bill itself had fewer
than three. "What is like it?" was then no strong answer, and the page opened on "Who crossed party
lines?" with two names.

## Decision

1. **One panel.** `components/ListPanel.tsx` is the list beside a filter form. It takes `pending` and
   sets the busy marker, the sign, the spoken word and the ease-in. `pending` comes from `useListLoad`,
   which counts the loads. A toolbar with no panel of its own (`NavArea`) draws `SearchingSign` alone,
   and eases the folder after it in the same way.
2. **When.** Nothing shows for 150 ms, the dimming included, so a fast answer never flickers.
3. **Where.** The spinner sits at the end of the search field, or beside the filter that was changed:
   on its label's line, or after the control when the line has room. With no room, or a filter folded
   away, it sits in the search field. It is drawn over the page, so nothing moves.
   - It belongs to the control that started the newest load. A second filter chosen during a slow load
     takes it along; opening a menu meanwhile does not. A date that loads as the reader leaves its
     field keeps it, whatever they pressed next.
   - A menu that takes several choices stays open, sometimes over its own label. The sign then sits in
     the search field, where it can be seen.
   - A field that can show it always keeps that space empty (36 px at the end of a text field, and
     before the clear button of a search field), so it never covers the words and they never move.
4. **How it ends.** The new rows ease in, from dimmed to full, over 240 ms. "Searching." is said once to a screen reader, and
   the list's own sentence says the result. Reduced motion shows a still ring and no easing.
5. **The check.** `k1031-options-check.test.ts` fails on a form that loads its list in a transition
   without these parts, and on a busy list panel drawn by hand.
6. **The opening bill** needs three related bills of its own state that the map would draw: at the
   map's own least similarity, and not removed. One constant sets both. The query stops at the third.
7. **An upward picker** (replaces the last sentence of decision 0902, point 7): it takes all its room
   only between its two answers. Once they have settled its rows sit against the field. While the
   reader is on a row it keeps its height, so that row never moves, until the pointer leaves the list.
8. **Votes that read alike.** When a chamber took two votes of one kind on a bill in one day, each is
   numbered in the order it was taken: "House passage, May 22, 2025 (1 of 2)". The count is of every
   such vote stored, so the number is the same in every link, note and member's row.

## Consequence

- A new filter form gets the whole state from one element.
- The opening bill still comes from the first match on `bills_list_latest`, with a key read more for
  each related bill that is similar enough.
