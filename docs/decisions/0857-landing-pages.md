# 0857 The home page and For organizations are landing pages with a few full-width graphics

- Date: 2026-12-22
- Task: K-955
- Changes: decisions 0153, 0205, 0447 and 0462 for these two pages; design spec sections 1, 2, 9 and 10

## Context

The owner judged both pages weaker than every competitor's: they described the product and showed
none of it. The owner chose, from working prototypes, a full-window map of the United States for the
home page and demos tied to scrolling on both pages, and allowed full-width graphics on these two
pages only.

## Decision

On `/` and `/for-organizations`, and nowhere else:

1. Most sections stay in the site's 1240 px frame. Only a few high-impact graphics run the window's
   full width: the map and the connections on the home page, and the roll call on For organizations.
   They sit on a dark surface (`.dark-band`), as does each page's closing band, whose contents stay
   in the frame. The colors are tokens in `globals.css`, the same in both themes. The header takes
   them while it sits over one.
2. The page opens with a headline above 56 px and two buttons, over real data: every state's 2026
   bill actions on the home page, one Senate roll call on For organizations.
3. The home map plays once when the page opens. The country is complete only at the year's last
   action. The Pause button stops it. The roll call fills its seats once.
4. A demo may hold its place while the reader scrolls through its steps. The scroll drives it and is
   never taken over.
5. With reduced motion or scripts off, every demo is drawn finished, and its height is final on
   first paint.
6. Every example is a real bill, vote, member or section of law, kept as a dated file in
   `apps/web/lib/landing/`, with its date and source beside it and links to the live records. Example
   client names, owners and positions are labeled as examples. These files are snapshots of the
   record, not mock data (hard rule 10).
7. The lists on the home page (this week, hearings, recent votes) stay live.

The scripts use the canvas and scroll events. No library is added.

## Consequence

The tile map of decision 0462 leaves the home page. The list of legislatures is one link away, on
the bills page. The rest of the site keeps the design spec's rules: no motion on load, no dark
sections, no slogans.
