# 0039 Legislator directory and a searchable voting record

- Date: 2026-11-21
- Task: K-32

## Context

- `/reps` showed only the members for the districts in the finder's cookie. Without the cookie it showed only the address form, so there was no way to browse the legislature.
- Design spec section 6 names a "Legislators index", and the person page's breadcrumb already said "Legislators" while linking to `/reps`. Technical spec section 17 defines `/reps` as "the user's district". Neither spec names a route for the index or sets its filters, sort, or paging.
- The person page listed the 15 most recent votes, with no search, filter, or paging, and no session figures beyond the model's scores, which do not exist until the vote model runs.
- Design spec section 4 sets page sizes for several lists, but not for a legislator directory or a person's voting record.

## Decision

- **Its own route, `/legislators`.** The directory of every sitting member lives at `/legislators`, not inside `/reps`.
  - `/reps` stays the cookie view of spec section 17. A directory inside it would make one page read the cookie for half its content and shared data for the rest.
  - The directory reads no cookie, so all of it comes through `sharedRead`.
  - The person page's breadcrumb now links "Legislators" to `/legislators`.
  - Design spec section 9 lists seven navigation items and no directory, so the directory is not in the navigation. `/reps` links to it in both states (with the cookie and without), and `SITEMAP_PATHS` lists it.
  - It is in `PUBLIC_ROUTES`.
- **Filters.**
  - Legislature: a `MenuSelect`. Its options are U.S. Congress, then each state with sitting members, and it defaults to all of them, as `/bills` does.
  - Chamber (both, House, Senate) is a segmented control. A unicameral chamber counts as Senate, the way `CHAMBER_KIND_SQL` treats it. The control is hidden when the chosen legislature has one chamber. A chamber the chosen legislature lacks (House, then Nebraska) is dropped, so the list never goes empty behind a hidden control.
  - Party (all, Democrats, Republicans, independents and others) is a segmented control. It uses the same rule as `partyKey`, so the filter and the party suffix agree.
  - Sort (name, district, tenure) is a segmented control. Tenure puts the longest-serving first and counts unbroken service the way the person page does (`SINCE_SQL`). District sorts by legislature, House before Senate, then district number, so 2 comes before 10.
  - Name search matches every word anywhere in the full name.
- **Cache keys use validated input only.**
  - The legislature must be two letters.
  - Chamber, party, and sort must come from their lists.
  - The page must be a whole number.
  - The name is cut down to letters, spaces, apostrophes, periods, and hyphens, at most 40 characters, in lower case.
  - Anything else falls back to the default, so junk query strings share the default entries.
  - An unknown two-letter legislature shows every legislature, and its entry is the only one junk can add (at most 676 of them).
- **Page numbers, 50 members a page.** The directory is bounded by the number of seats (about 7,400 state legislators and 535 members of Congress), so an offset is cheap. The pager can then show "Previous page" and a total ("Members 51 to 100 of 147."). A page past the end shows the last page, as workspace tables do.
- **Voting record on the person page.** It replaces "Recent votes".
  - The record covers one session: by default, the session of the member's most recent roll call. A `MenuSelect` picks an earlier one, and it appears only when there is one.
  - It counts roll calls only. Committee report signatures are not votes (rule 9) and stay out of every count. Party breaks come from `core.vote_cast_flags`.
  - A sentence above the list gives the figures: "Voted on 412 roll calls in the 2027-28 session, missed 6, and broke with party on 18." Each number links to its filter.
  - "Voted on" counts Aye and Nay, and paired votes on the side they were paired on, which matches the vote page's roll call filter. "Missed" counts every other position (not voting, excused, absent, present), so the numbers add up to the segment counts.
  - The filters are All, Aye or Nay, Aye, Nay, Not voting, and Broke with party, each with its count, plus a search by bill number or title words. "Aye or Nay" is the filter behind the "Voted on" figure. The search uses the same matcher as `/bills` (`billSearchSql`), so ESSB 5001 finds SB 5001, and also matches the short title, which the record shows and the shared search vector leaves out. A roll call on no bill matches no search.
  - The record pages by keyset, 40 roll calls a page, newest first, with "Show older roll calls". This matches the session vote grid. The page is chosen first and only its roll calls are tallied, through the `vote_casts_vote` index (Alembic revision `k32_vote_casts_vote`), since the other cast indexes lead on the person or skip casts linked to no one.
  - The record without search words is shared through `sharedRead` and tagged with the person. A search reads the database directly, as `/bills` does.
  - The session and search forms carry the sponsored-bills pager (`billsAfter`, `billsN`) as hidden inputs, so they leave that list on its page.
- **Scroll position.** Filter, sort, chamber, and session changes, and the search forms, navigate on the client with `scroll={false}` (`Segmented`, `Pager`, and `next/form` gained a `scroll` option), so the page stays where the reader left it. A pager link instead goes to its list's heading (`#votes`, `#directory`), because the new rows start there.
- **Stacked rows at 640 px.** Tables with class `stack` drop their header at 640 px and below. Each row becomes a block, and each cell after the first gets its column name as a 13 px, weight 600 label in sentence case, taken from `data-label`.

## Consequence

- The "Makeup of the legislature" seat chart that design spec section 6 puts on the legislators index is not built here. It belongs on `/legislators` once it is built.
- "Your legislators" in the navigation is not marked current on `/legislators`.
- A member who serves in two chambers at once (none do today) would appear once for each seat.
- The member card's CSS class was `rep`, the same class as the Republican party color, so every Republican party suffix (R-12) drew the card's top border and padding, and every card took the Republican red as its text color. The card class is now `rep-card`. This changes the look of the cards on "Your legislators" and the home page: their text is no longer red.
