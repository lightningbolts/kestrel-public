# 0294 The line above a page title is a list of parts

## Context

The design spec (section 4) gives every page a metadata line above its title, but not a format for it. Each page built its own line. The vote page read "H.R. 2347, Passed, Senate floor, Thursday, Nov 19, 2026": a monospace, letter-spaced bill number, then commas between facts that themselves contain commas. A draft's line used periods instead. The owner called these lines messy and asked for one cleaner format everywhere.

## Decision

- `PageShell`'s `eyebrow`, and the side panel's, take a list of parts. `components/Eyebrow.tsx` draws them in the small muted line, with a middle dot between parts. The dot is a CSS `::before` with empty alternative text, so screen readers do not read it. A null or empty part is skipped.
- In this line, a bill number uses the body face at weight 600, not the monospace `.bill-no` face that tables use.
- A part starts with a capital when it starts a phrase, for example "Subcommittee of …", "No longer active", or "Last edited by …".
- A single string still works, for pages whose line is one fact.

## Consequence

The vote page now reads "H.R. 2347 · Passed · Senate floor · Thursday, Nov 19, 2026". A new page passes its facts as a list and cannot drift into its own separators.
