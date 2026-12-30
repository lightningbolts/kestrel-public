# 0820. Save bills in the browser, and offer rather than act on a track intent

## Context

A signed-out visitor could not keep a bill without an account, and a click on Track was lost at sign-in. Public pages are shared between signed-out readers by the edge cache, which a cookie would break. Residents had no short path from their address to their legislators' week. Several shared components belong to other tasks, so this work stays in the pages.

## Decision

**Saved bills.** Up to 25 bills, the Free plan's limit, live in `localStorage` under `kestrel.shortlist.v1`. No cookie and no request. Every read is checked, because anything may have written it: a link must be a bill page here, with no `.` or `..` part, plain or encoded. A removal the browser refuses says the bill is still saved. Save is on the bill page; the drawer is there and on `/bills`. List rows have no Save button.

**Moving them.** A signed-in reader clicks once on `/bills`, which posts the ids. The server checks them again and adds them in one transaction. On the Free plan it takes what fits, in the order saved. Only the ids it reports as moved, or as no longer in Kestrel, leave the browser.

**Which list.** Only a workspace-wide list: the one named Watchlist, else the only one, else a new Watchlist. Never a client's list, even when it is the workspace's only one, because its items carry the client and that client's guests would read them. With several and none named Watchlist, or no room on the plan for a new list, nothing moves and the reader is told to choose with Track.

**Which workspace.** Both one-click actions use the workspace the reader was last in, else their only one, else a new personal one. With several and none current they change nothing and say to choose.

**Track intent.** `?intent=track` never changes data. The page removes it from the address, then focuses the Track button and does no more. It does not open the menu, which would show private names nobody asked for. A list row adds `track=<bill id>` so one row answers.

**Workspace names.** The bill page says Open in workspace, and its My positions toggle now says Your workspace in place of the name. No workspace or list name is in the HTML of the bill page, `/bills`, or `/reps`, nor in the data a public page's Track and Follow buttons carry; the buttons do carry each workspace's web address. The reader must still tell several workspaces apart, so when they open a menu themselves, the button asks the server for the names, as the signed-in reader, and shows them in that menu only. A workspace page's own Track button has its names from the start.

**Your legislators.** The `/reps` strip sits above the cards in each of its two sections, state legislators and members of Congress apart. It shows hearings in the next 7 days, held by a committee one of them sits on or with a bill one sponsors, and party breaks of the last 7, from `ml.member_party_breaks`. Follow all adds everyone or, at the Free limit, no one. `/hearings?mine=committees` lists their committees' hearings, and `?mine=legislators`, where the strip continues, adds those with a bill they sponsor. Each is one query for all the committees. Both read the district cookie, so neither enters a shared cache.

**Open for testimony.** The `/bills` link opens `/hearings?agenda=testimony`: the hearings `takesTestimony()` accepts, so no floor session, work session, committee vote, or hearing already held or cancelled. The Past list has no such filter.

**Vote lists.** A close vote is decided by 3 votes or fewer, the rule in `insights/votes.py`, by the tally its row shows (`shownTally()`): the counted casts, else the printed totals when no cast is stored. Close votes and Party breaks look through the newest 500 floor roll calls, show at most 50, and say so.

**Anchors.** `#sec-<n>` on the bill page is a list of the newest text's sections, each linking to the same anchor on the text page. `#member-<id>` is a folded list under the roll call.

## Consequence

Saved bills do not follow a visitor to another browser, and clearing site data removes them. Changing another hearing filter drops My legislators' committees, because the filter form does not carry it. A public menu with several choices takes one request to open. The person page still names each workspace beside its follow alert when two or more follow that person (decision 0046); this task leaves that as it is. A close vote older than the newest 500 roll calls is not in the ready-made list. Without scripts there is no Save button; Track, the pills, the quick links, and Follow all still work.
