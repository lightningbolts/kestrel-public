# 0653. Topic alerts written as a sentence, read by fixed rules

## Context

Alerts covered one bill, a list, a client, followed legislators, or whole jurisdictions. A rule's
`filter` scope existed in the schema but matched nothing, because the spec never defined its fields
(decision 0018). On 2026-12-07 the owner asked whether Kestrel had alerts by natural language, and
asked for them, built with care for the interface, speed, efficiency, and correctness.

## Decision

- A topic alert is an `app.alert_rules` row per channel with the scope
  `{"filter": {"key", "said", "q", "text", "jurisdictions"}}`. `key` groups one alert's rows, and
  `said` keeps the member's sentence for the list. No migration: the column and the scope key exist.
- The sentence is read in the browser and on the server by fixed rules (`lib/topicAlertKinds.ts`),
  not a language model: states by name or capital code, Congress, D.C., activity words (hearing,
  vote, signed, vetoed, introduced, passes, amended, fiscal note, takes effect), email, and "text" or
  "mentions" for a text search. What is left, less filler words, is the topic, kept as a web-search
  query with quoted phrases, `or`, and `-word`. Fixed rules are instant, free, the same every time,
  and need no per-user daily limit (AGENTS.md rule 18). The member sees and can edit every field
  before saving, so a misread costs a click, not a silent wrong alert.
- The dispatcher (`alerts/match.py`, `topic_hits`) tests every topic rule for an event in one
  statement: `websearch_to_tsquery('english', q)` against the bill's own `core.bills.search` row, and,
  for rules with `text`, against the bill's newest `core.bill_text_search` chunks by bill id. Both
  are index lookups for one bill, so the cost per event stays flat however many alerts exist. A
  filter with neither a usable query nor a jurisdiction still matches nothing.
- The preview counts bills with the chosen activity in the last 7 days that the alert would have
  sent, by the same rule, starting from that week's events and testing each bill. Starting from the
  bills the words match took 38 seconds in production for "housing" with text; starting from the
  events took under 4. A 6-second statement timeout covers a busy week, and the screen says the
  count could not finish rather than guessing a number. A client guest's preview, like their alert,
  covers only their client's bills.
- Removing an alert pauses its rows and empties their event types instead of deleting them, so the
  alerts it already sent stay in the bell (a delete cascades to `app.deliveries`). A member keeps up
  to 25 topic alerts per workspace. Email and the after-enactment dates follow the plan rules of
  bill alerts (decision 0128).

## Consequence

Members can watch a subject across every state and Congress without first finding the bills. The
reading is deliberately simple; a sentence it misreads shows plainly in the fields, where the member
fixes it. A language-model reader could be added later behind rule 18's limits without changing the
stored scope.
