# 0821. Assistant prompts on votes and comparisons, search dialog actions, and table row keys

## Context

K-920 (plan tasks T13, T14 step 1 and 2, and T17 step 2) puts one-click Ask Kestrel questions on roll calls
and version comparisons, adds actions and a signed-out reader's recent pages to the search dialog,
and adds two keys for a focused workspace table row. The design spec reserves Cmd-Enter and
Ctrl-Enter for opening a row's full page in a new tab (section 10) and has no rule for the rest.

## Decision

1. **The questions carry ids, in their text.** The ids go in the words the reader sees and can edit. A roll call's question names the state,
   session, bill number, `bill_id`, and `vote_id`. A comparison's names the bill (state, session,
   and number on the public page; state and `bill_id` in a workspace, never the workspace) and both
   `version_id`s. The version's id is used instead of its ordinal: `get_bill_text` takes the id, and
   an ordinal can move when the source adds or reorders a version.
2. **The questions only ask what the tools can read.** `get_vote` returns each member's party and
   vote, the query tool reads committee membership, and `get_bill_text` returns one version's text.
   "Ask about party breaks" shows only when a member broke. "Ask about committee members" names the
   highlighted committee, else the vote's own, else the committees the bill was referred to. "Ask
   about policy changes" shows only when the comparison has changes to read.
3. **A click never runs a model.** The button fills the drawer's field; the reader's own Send runs
   it (AGENTS.md rule 18, decision 0729). `AskAboutButton` imports only the open event.
   The click always starts a new chat bound to the page on screen and its subject (`openAsk` with
   `fresh`), because an open chat keeps the subject it began with and would send a question about
   one bill with another bill's id. The open chat keeps its unsent draft, and the drawer's chat
   list shows a chat that has only a draft, so the reader can go back to it. A page's question left
   as it was is dropped when the next one opens. The Ask button in the header and the search
   dialog's Ask row still continue the open chat.
4. **Actions show on an empty query and after `>`.** Text after `>` narrows the actions and is never
   searched or offered to Ask Kestrel. Inside a workspace they are the four views, Hearings, Client
   conflicts, Your alerts, Reports, and the theme; on the public site, Hearings and the theme. A
   view action keeps the open folder and its filters, and opens all tracked bills from any other
   page. Client conflicts shows only when the workspace's own menu links to it, since that menu
   knows the reader's role. The theme action presses the footer's own switch, so the two agree.
5. **Cmd-Enter and Ctrl-Enter open the chosen row in a new tab** and leave the dialog open. Before
   this, the dialog treated them as Enter. A row with no page (the Ask row, the theme) does what
   Enter does. Enter alone clicks the row's own link, so it opens the side panel or the full page
   just as a click does (decisions 0042 and 0222). The marked row is kept by name, not by place:
   recent bills that arrive late go above it and never change what Enter opens.
6. **A signed-out reader's recent pages stay in the browser.** `lib/recentPublic.ts` keeps the last
   10 bill, vote, and legislator pages in `localStorage`, never in a cookie and never sent to
   Kestrel, so public pages stay in the edge cache. Each row is read from the page's own head once
   it is on screen, and a stored row whose address is not such a page is dropped: the
   address must be one a browser opens as written (no "." or ".." part, plain or escaped) and match
   the real route (`isBillRoute` for a bill). A signed-in
   reader's visits are not kept there and the list is not shown to them.
7. **X and P act on a focused workspace table row.** X clicks the row's box, so the bulk bar counts
   it as it counts a click. P opens the position menu on the bill's current grade, as the Down arrow
   does; a click would open it on the first grade, one Enter from setting it. A row without the
   control leaves the key alone. The shortcuts dialog lists the two keys only inside a workspace,
   where they work. There is no single key for Mark all as seen: it could clear a folder by accident.

## Consequence

The search dialog reads the page once as it opens and makes no new request. A new workspace page or
folder view needs a line in `searchActions` to be reachable there.
