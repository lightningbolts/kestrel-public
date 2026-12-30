# 0865 Start a workspace from a state and a topic

## Context

An empty workspace offered one start: paste bill numbers. A reader who knows only a subject, such as
prescription drugs, had to leave, search, and come back. K-951 already has the topic interpreter
(`lib/topics/interpret.ts`) and the open-bill read (`topicBills` with the open status), and K-634's
topic alerts already save through `saveTopicAlert` with its 25-alert and email plan rules.

## Decision

- `EmptyWorkspaceOnboarding` offers `StartByTopic` first and keeps the paste form second and
  unchanged, on both pages that show it: the workspace home and Insights.
- The topic start is a GET form: one or more legislatures (defaulting to the paste form's default,
  Washington when loaded), capped at four per request in the address and on submit (the topic
  page's own limit), and a topic in plain words, with example topic links carrying the same
  choices. The address holds `start`,
  `topic`, and one `legislature` per chosen abbreviation. Error and note parameters are fixed short
  codes mapped to fixed wording, never text from the address. A saved confirmation shows only when
  the address carries `startSaved=alert` and the page finds a matching live topic alert of this
  user in this workspace.
- The suggestions load inside a Suspense boundary from `loadStartSuggestions` on a public read-only
  connection, so the page streams and shows visible progress. It calls `interpretTopic` and calls
  `topicBills` with `group: "open"` for each chosen legislature (at most four), takes up to 10 bills
  round robin across legislatures, sums the total open count, and shows the terms searched, the
  sources and their recorded as-of time. It never invents an as-of time: with no recorded source
  time, `SourceLine` uses the site's existing "No source is recorded yet." wording. Nothing is
  stored and no alert is made until the reader submits a form.
- Every bill box starts unticked. With open bills the reader sees the alert check box, then one
  filled button, "Add selected bills", which accepts ticked bills, the alert alone, or both. With no
  open bills there is no alert check box: one filled "Save topic alert" button saves directly. The
  filled "Find bills" button is used only until results are shown, so at most one filled button is in
  the topic section at a time.
- On submit, the action first confirms in a short read-only transaction that the user can edit the
  workspace; viewers, client guests and outsiders run no bill read. Then one cheap query checks
  that each ticked bill (at most ten) is still open, matches the topic, and belongs to a chosen
  legislature, independently of the current suggestion ranking. That read runs on the public
  read-only connection before the write transaction, so it is not held while the workspace list
  lock is held. The bill check does not re-run the suggestions.
- Adding calls `addBillsById` with an Undo token, like the topic comparison page. The target list is
  the selected open list only when it belongs to the workspace and has no client (`client_id is
  null`); a client's list is never used. With no workspace list, `ensureWorkspaceWatchlist` makes or
  picks Watchlist. A forged list id is refused. When bills and a topic alert are saved together, the
  toast says Undo removes the bills only, not the topic alert.
- A topic alert saves through `saveTopicAlert` with the interpreted topic, the chosen legislatures
  as places, event type `bill.introduced`, and channels `in_app` plus `email`. It is offered only
  when every chosen legislature can take a topic alert (states, D.C., Puerto Rico, and Congress);
  choosing a place that cannot take one still adds its bills and does not offer the alert for it.
  `saveTopicAlert`'s `cleanDraft` removes email on the Free plan and enforces the 25-alert limit, so
  there is no second alert path.
- Counts and "Showing N of M" link to the workspace topic page with `status=open` and every chosen
  legislature (named in the topic's places, plus `state=` for one or `states=` for two to four), so
  every marked count opens the same bills behind it. With zero or one open bill, an ended-bills
  link opens the topic page with `status=ended`. Ended bills are never shown as open, and no weak
  matches are added. A topic whose
  words are only stopwords asks for another topic.
- Adding opens Table view. If only an alert was saved, the action returns to the same page with the
  start choices and confirms the channels and that it sends as soon as a new bill on the topic is
  filed in those legislatures. With `ActionForm`, adding is an in-place action with the Undo toast
  and a navigate to Table view; without scripts the server action redirects with fixed codes.
  Refusals name what was left out (including the Free plan's 25 bills) or why the request was
  refused.
- The topic is read and matched only through `lib/topics/interpret.ts` and `topicBills`; this task
  does not add a matcher or change `lib/topics/*`, `lib/data/topicCompare.ts`,
  `lib/data/topicAlerts.ts`, or `lib/data/lists.ts`. New user-facing wording comes from
  `~/kestrel-runs/briefs/K-966-copy.json` (Gemini 4 Neon) word for word.

## Consequence

An empty workspace can start from a subject and a legislature as easily as from a list of bill
numbers, with bounded reads, links to the bills behind every count, and no invented freshness or
address-driven confirmations. The screenshots at 320, 375, 768, and 1440 px in light and dark are
listed in the pull request.
