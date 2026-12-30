# 0058 Bill page layout, Back link, and folded lists

## Context

The owner asked for four things after comparing the bill page with StatePulse: long parts such as
the full bill text should fold or move to their own page; every page that is not the home page
should have a back button; there should be more boxes, used more consistently; and pages should
load faster. Decision 0056 had put the full text and the diffs on the bill page itself, which made
a long bill page several screens of serif text and made every bill page read and send the text.

## Decision

1. **Text page.** The full text and "What changed" move to `/bills/<state>/<session>/<bill>/text`,
   a public route. The bill page keeps a "Bill text" box listing every version (with its date, the
   official text link, and its page count), and two buttons: "Read the full text" and "What
   changed between versions". An old bill-page address with `version`, `from`, or `to` redirects
   (308) to the text page with the same choice.
2. **Folded lists.** History shows the 10 newest actions, votes the 3 newest, and sponsors the
   first 12; the rest folds under a native `<details>` line naming the count ("Show all 37
   actions"). The folded history repeats the table's fixed columns, so both parts line up.
3. **Boxes.** On the bill page, "What it does" and "Where it stands" sit in boxes like the other
   sections, and each aside group (Have your say, Public hearing, Who is behind it) is its own box.
   The design spec's rule against a box that only groups two lines of text is dropped for this.
4. **Back link.** The breadcrumbs component draws a small Back button first. The tab keeps a trail
   of the Kestrel addresses it has shown (in session storage): a step to the address before the
   last one is a step back and drops the last one; a full load from outside Kestrel starts a new
   trail. With two or more addresses on the trail, Back goes back in history, so filters and scroll
   come back; otherwise, and without JavaScript, it links to the last breadcrumb link. Back never
   leaves the site. Every page with breadcrumbs gets it; the home page has none.
5. **Speed.** The bill page reads the bill, the reader's district, and the reader's id at once,
   then the reader's legislators, the version list, and the reader's track targets at once. It no
   longer reads any version's text, so its HTML is smaller. The text page reads the text and the
   diff at once.

## Consequence

A reader of a long bill scrolls one screen of facts before Votes, and opens the text on its own
page. Links shared with `?version=` from before this change still land on the same text. The
site-wide speed work (cache lifetime, prefetching) is a separate task.
