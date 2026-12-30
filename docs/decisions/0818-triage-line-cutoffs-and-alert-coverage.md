# 0818. The caught-up triage line, stale-position review, cutoff warnings, and alert coverage

## Context

K-917 (plan tasks T5 and T6) asks the workspace to say what still needs attention once nothing is
new, to jump from a stale position to the exact version comparison, to warn of cutoffs, and to
show which tracked bills the user's alerts do not cover. The spec fixes the cutoff line's words
and its 3-day `--warn` threshold (design spec section 11) and reserves yellow for "new since you
last looked" (design spec section 1, decision 0047), but it is silent on the rest:

- how to count stale positions when one bill has several holders;
- which hearing counts as "next";
- how the web app decides which cutoff binds a bill, a rule that so far lived only in the worker;
- what "covered" means for an alert, and what counts as a paused rule or a delivery issue.

## Decision

1. **Triage reads live in `apps/web/lib/data/triage.ts`.** Every read runs inside the page's own
   workspace transaction, so row-level security narrows it (a client guest sees only their own
   client's positions and list items), and every query also names the workspace (rule 16).
2. **Positions to review count distinct holders.** A holder is a bill and a client (or the
   workspace's own position). The `REVIEW_DUE` predicate from `lib/data/positions.ts` flags a
   holder whose position was set against a version with a lower ordinal than the bill's newest
   live version; dates never enter it (decision 0141). Only bills still on an open list count.
   Each holder links to the workspace bill page at
   `?tab=text&from=<position's version>&to=<newest version>&review=<client id or "workspace">#diff`.
3. **The next hearing** is the earliest hearing with a tracked bill on its agenda that is not
   removed, not `cancelled`, not `held` (concluded), not past its `ends_at`, and started no more
   than three hours ago (the upcoming list's grace in `lib/data/public.ts`).
4. **Cutoff rules are a line-by-line port** of
   `services/ingest/src/kestrel_ingest/insights/cutoffs.py` (`cutoffApplies`, `cutoffCleared`,
   `cutoffBinds`): origin and opposite chambers, policy versus fiscal committees, the fiscal
   referral exemption from the policy cutoff, and closed stages. A bill is **near a cutoff** when
   a cutoff that binds it is 0 to 3 days away, counted from today in the legislature's own zone
   (rule 7). A bill **missed a cutoff** when a passed cutoff of a session that covers today still
   binds it and the bill's session is in session (decision 0107); it is listed once, under the
   latest such cutoff, and not again as near a later one, as the worker's cutoffs panel does
   (decision 0315). If either side's rules change, both must change; `k917-cutoffs.test.ts` pins
   the cases.
5. **The caught-up line.** With no new events and a `triage` prop, `SeenBar` renders one calm line,
   "No new activity." then the positions to review, the bills near or past a cutoff, and the next
   hearing, separated by middle dots. Nothing in it is yellow. A count that covers one bill links
   straight to it; a larger count links to the "Needs attention" list just under the line, a
   native `<details>` that works without scripts and carries an as-of line. When exactly one cutoff
   is near or past, its full line (deadline, date, exemption note) and the source line show in the
   open, since no list repeats them. Without the prop the bar renders exactly as before. The
   workspace home reads the triage in its own transaction, and only when it tracks a bill and
   nothing on its bills is new.
6. **The review banner.** `VersionDiff` takes an optional `reviewPosition`: a banner over the
   comparison, "Reviewing position set on {version}", and a Mark position reviewed button in an
   `ActionForm`, which posts to `markReviewedAction` with scripts off. It sends the stamp the page
   read (K-912), so a position changed by someone else is refused, not signed off. The grade stays.
   The workspace bill page resolves `review` with `reviewFor`, inside the workspace transaction: the
   holder's position must be visible to the reader (row-level security) and still due for review,
   or no banner shows. While it is due, the comparison is the position's version to the newest one,
   even from a link opened after another version arrived. A viewer or client guest sees the banner
   without the button.
7. **Alert coverage** on Your alerts, under "Coverage and delivery", shows three linked figures:
   - **Uncovered tracked bills:** bills on an open list the user can read that no active rule of
     the user's covers. A rule is active when it is not paused and has event types. It covers a
     bill as the dispatcher's `scope_items` does: by the bill, a list or client holding it, or its
     legislature (id or abbreviation), with `min_priority` met by some item. Follow rules on a
     legislator and topic rules do not count: they fire on a person's or a topic's activity, not
     on the bill's movement. A client guest's Slack rule covers nothing, as the dispatcher skips it.
   - **Paused rules:** alerts the user turned off with event types and channels still chosen
     (topic, list, bill, and legislator alerts), each with Resume, which saves the alert on with
     its kept choices through the existing save actions; plus the user's paused Slack rules,
     linked to Slack settings.
   - **Recent delivery issues:** the user's own deliveries with status `failed` in the last 7
     days, each linked to its bill and its alert history.
   Each figure opens its list at `/w/[ws]/alerts/coverage?show=uncovered|paused|issues`, a GET link
   that works without scripts. The lists sit outside settings because the settings tabs load with a
   skeleton, which a list switch or a pager would flash (decision 0810). Alert history links to the panel. The redundant-channel note
   the plan suggests is left out: a delivery is unique per user, event, and channel, so overlapping
   list and bill rules never send twice.
8. **No list stops at 50.** The lists under the caught-up line show the first 50 rows and link to
   `/w/[ws]/attention?show=reviews|near|missed`, a signed-in page that pages through all of them
   from the same read. The coverage lists page the same way; failed deliveries page in SQL, and a
   page past the end shows the last one.

## Consequence

The workspace home shows the triage line, the bill page shows the review banner, and Your alerts
shows the coverage panel. The home runs the triage reads only when it is caught up.
The cutoff rules now exist in Python and TypeScript, so a change to either must change
both.
