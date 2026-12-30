# 0280 A version an amendment draft uses keeps its sections and line map

- Date: 2026-11-28
- Task: K-184 (California version text), review of #300

## Context

An amendment draft stores its edits by section id: `app.draft_revisions.section_id` holds a
foreign key to `core.bill_version_sections`, and `app.amendment_drafts.sections` holds edited
text keyed by section id, with no foreign key (a rebase writes it there). The generated
amendment language cites page and line from the version's line map (spec section 16).

A version's text can be replaced under the same version id: a corrected print, a PDF that
replaces an HTML page, or a newer California XML (decision 0272). The spec covers a new version,
for which the draft page offers a rebase, but not a correction of the version a draft is built
on. Two ways of rewriting the sections each break a draft:

- Deleting and inserting every section failed on the revision foreign key, so the new text was
  never written, and it silently dropped edits that a rebased draft holds only in its JSON.
- Writing the new split onto the stored rows by ordinal kept the ids, but when a correction
  shifts sections, a saved edit to one provision lands on another, and the generated language
  cites the wrong lines.

The normalizer cannot read `app` tables.

## Decision

- A new function, `app.version_has_drafts(version, section ids)` (Drizzle migration 0018), is
  true when an amendment draft is based on the version or a draft revision holds one of its
  sections. It is `stable security definer` and returns only that boolean. The normalizer may
  run it, and gets usage on the `app` schema for that alone, with no table privileges.
- The function runs as the tables' owner with no user set, so `app.amendment_drafts` and
  `app.draft_revisions` join `memberships`, `invitations`, `users`, and `channel_identities`
  as tables whose row-level security is enabled but not forced on the owner. No login role owns
  a table (rule 15), so every login role is still bound by the policies; only functions owned
  by the owner see past them, and this one is the only such function that reads these tables.
- When a version that already has text gets a new one, `publish_text` asks it once. A version a
  draft uses gets its new text, diffs, and queued summaries as usual, but keeps its line map and
  its sections, ids and bodies, as they were: the base the draft's edits and citations were
  written against. Any other version's line map and sections are written from the new text,
  deleting and inserting as before.
- `set_version_sections` asks the same question itself when a caller has not.

## Consequence

- A correction never moves a saved edit to another provision, and never drops one.
- A drafted version's sections and line map can lag its text until no draft uses it and its
  text changes again. A draft built on it later starts from the same older sections. Carrying
  drafts onto a corrected text is the spec's rebase, which a later task can offer for
  corrections too.
- One extra round trip when a version that has text gets a new one.
