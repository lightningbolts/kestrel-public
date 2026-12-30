# 0751 The page subject carries the record's real id

- Date: 2026-12-12
- Task: K-797
- Builds on: decisions 0718, 0722, 0749, 0750

## Context

K-796 sent the page's subject with each Ask Kestrel turn, but the subject's `id` was the page's own
path id: a public bill carried `wa/2025-26/HB-1960`, never the bill's UUID. The owner opened the
drawer on WA HB 1960; the model called `get_bill` with the number it had been shown, `uuidArg`
refused it, the model had no id to try next, and the answer's checks reported one number missing.
Kestrel's tools take UUIDs only, so a subject must carry the id a tool can use.

## Decision

- **The page renders its real id.** A page that loaded one entity passes the row it already has to
  `PageShell`'s optional `subjectId`, which writes `data-subject-id` on `<main>`. The bill, person,
  committee, vote, and workspace list pages do this; no page reads anything new for it (rule 25).
- **The subject prefers the real id.** `pageSubject(doc, pathname)` reads `[data-subject-id]` and
  returns it as `id` when it is a UUID. When the attribute is absent it keeps the path id, so a page
  that draws none behaves exactly as K-796 did and the K-796 tests stay unchanged.
- **The prompt names the argument.** When the subject id is a UUID, `assistantSystemPrompt` adds one
  line after the existing subject line telling the model to pass the id to the matching tool
  (`bill_id`, `person_id`, `committee_id`, `vote_id`, or `list_id`) and not to search for it. A
  dashboard and a law have no such tool, so they add nothing. The K-796 subject line is untouched.
- **The first read is seeded.** A pure `repairToolArgs` in `lib/assistant/subjectArgs.ts` replaces a
  value that names the page (its title, its path id, or an empty value) with the subject's UUID. A
  real UUID and another record's number are left alone, so the refusal still sends the model to
  search. Both loops call it immediately before the tool runs, and both see no subject once the chip
  is removed.
- **A refusal is actionable.** `uuidArg` now names the search tool that returns the id (search_bills
  for a bill, search_people for a person, a search tool otherwise). If a turn's last step was a
  refusal and no answer follows, the key-path and on-device loops return a plain next-step line: "I
  could not find that record. Try the bill number with its state, such as WA HB 1960."

## Consequence

- The model receives an id it can pass on its first read, so the page's own question no longer ends
  in a refusal and a missing-number check.
- The wire subject keeps the same three fields (`type`, `id`, `title`); only the value of `id` becomes
  the entity's UUID when the page has one. A saved chat still stores no subject (decision 0750).
- The new attribute is inert markup on the page; scripts and styles do not depend on it. The repair
  is a pure function, so it runs in the browser's on-device loop without a network call or a new
  dependency.
