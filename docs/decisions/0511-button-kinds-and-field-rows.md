# 0511 Button kinds, remove actions, and field rows

- Date: 2026-12-04
- Task: K-452

## Context

The design spec (section 4, "Buttons", "Fields", "Controls") names three button kinds: primary, plain (ghost), and quiet. The site had grown one-offs around them: the header's Sign in restyled a primary pill as a link, the bill list's Track restyled a primary pill as a plain one, the bill search drew 52 px and 48 px controls, the quiet button was underlined at rest, remove actions were drawn four ways (an underlined text link, a plain pill, a faded muted word, and the danger pill of decision 0295), disabled buttons changed under the pointer, and a field and its button (the drafting page's Title and Save title, Client and Save client) sat at different heights with their own spacing.

## Decision

- **Kinds.** Primary, plain, and quiet as the spec says, plus danger (decision 0295) for taking away shared workspace data behind a confirm step: a list's Remove, a report's Delete, a lobbying entry, a member, an invitation, a Slack channel. Danger uses `--bad`, never red, which means Republican. The quiet button is underlined only under the pointer.
- **Removing your own follow or visit** (Unfollow, Remove from your history) is reversible and personal, so it is the small plain pill, not danger.
- **One disabled look** for every kind: dimmed, the arrow cursor, nothing changes under the pointer. Every button keeps the 2 px navy focus outline.
- **Sizes.** 44 px, and 36 px for the small size in table rows, toolbars, and asides, 44 px at 900 px and below. A `.btn` rule outside the shared ones may set its own height or corners only on an allowlist with a reason (`test/k452-buttons.test.tsx`).
- **Field rows.** A field and its button are one component, `components/FieldRow.tsx`: the label 6 px above, then the 44 px field taking the room left and its button 8 px after it, the button wrapping under the field when the column is too narrow.
- **Rows with one action** (the Following aside) are a ruled list, the words on the left and a small plain button on the right, with no box.

## Consequence

- Pages draw buttons only through the shared classes; a new one-off fails the button test.
- Running-text quiet links ("Add note", "Use my location") are no longer underlined at rest.
