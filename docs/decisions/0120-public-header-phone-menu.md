# 0120: The public header's phone menu

## Context

The 2026-11-25 user test (finding F-42) found that at 570 px the public site's section links ran
off the right edge: at 640 px and below they sat in one row that scrolled sideways with its
scrollbar hidden, so "For organizations" was cut off with no cue that more lay beyond. Design spec
section 9 names the eight sections but not how they fit a phone, and sections 4 and 10 ask for a
page that reads correctly at phone width. The workspace app already moves its folder tree into a
drawer at 640 px (decision 0083).

## Decision

At 640 px and below the row of section links is hidden and a Menu button sits after Search and
Sign in (or Workspace). The menu is a `<details>` disclosure (`SiteMenu`), so it opens and closes
with scripts off. Its panel (`role="dialog"`, named "Site menu") opens over the page under the
header, pushes nothing down (section 10), and lists the same eight links, the reader's own section
underlined as in the full row. With scripts, opening it moves focus to the first link; Esc, the
Close button, a click outside, or a followed link closes it, and Esc and Close put focus back on
the Menu button. The Close button shows only with scripts (`@media (scripting: enabled)`); without
them the Menu button closes the panel. At 400 px and below the Search button keeps its icon and
moves its word to a screen-reader label, so the header's one line fits at 320 px. Above 640 px
nothing changes. The labels "Menu", "Site menu", and "Close" came from Gemini Neon.

## Consequence

No public page scrolls sideways because of the header at 320, 390, 570, 768, or 1440 px. The
section list stays in `app/(public)/layout.tsx` and is passed to `SiteMenu`, so the full row and
the menu cannot drift apart. The menu is not modal: Tab may leave it, and it stays open until one
of the closing actions above.
