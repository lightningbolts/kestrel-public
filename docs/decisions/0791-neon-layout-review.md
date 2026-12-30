# 0791 Pre-launch review of the Neon layout and footer changes

- Date: 2026-12-18
- Task: K-890
- Review of: K-883 and K-886. Reads against design spec sections 4, 9, and 10, and decisions 0205, 0683, 0707, and 0719.

## Context

K-883 and K-886 changed several public-layout behaviours after the December 2026 redesign:
page widths, the plan CTAs on `/for-organizations`, the mobile footer, and the law treemap
labels. The pre-launch review checked each against the spec and the repo's standards.

- K-883 set every `PAGE_WIDTHS` route to `wide`, against design spec section 4 ("Reading 820 px:
  Prose and one-column tools: address search, the bot page") and decisions 0683 and 0707.
- K-883 made the footer columns native `<details>` on phones; K-886 replaced that with a button
  and an animated grid-row panel, so the footer no longer worked with scripts off and animated
  a decorative panel.
- K-883 aligned the three plan CTAs with a flex column and `margin-top: auto`; the alignment fits
  the spec's three-column plan row.
- K-883 fixed the treemap's singular counts (`1 section`, `1 bill`) and shortened overflowing
  citations to the section number, which keeps the map readable without changing its shading.

## Decision

- **Footer.** Each of the four footer columns is a native `<details>` group with a `<summary>`
  heading (decision 0205, reviewed here). It renders open by default, so scripts off shows every
  link and the desktop footer is a plain four-column grid with no chevron or pointer. With
  scripts on a phone (640 px and below) the groups start closed and open individually, pushing
  only the content below them. The chevron rotates over 160 ms; `prefers-reduced-motion: reduce`
  turns the transition off. This replaces the spec's "two columns at 640 px and below" footer
  layout with the one-column accordion, and removes K-886's animated panel.
- **Page widths.** Keep K-883's full site frame (`wide`) for `/account`, `/account/ai`,
  `/assistant`, `/bot`, `/privacy` and `/terms`. The owner chose one consistent frame over the
  spec's 820 px reading width for these pages on 2026-12-18; this supersedes design spec section 4
  and decisions 0683 and 0707 for them. The `/reps` address form stays at reading width. Every
  list and detail page in a section shares one width, every route in `PAGE_WIDTHS` resolves to a
  real page, and every public page uses its table entry.
- **Kept.** The plan CTA alignment (flex column, `margin-top: auto`) and the treemap label
  fallback and pluralisation remain as K-883 wrote them.

## Consequence

- The footer works with scripts off again, and opening a group on a phone moves only what sits
  below it.
- Account, assistant, bot and legal pages share the 1,240 px site frame with the rest of the site.
- `test/k890-neon-layout-review.test.tsx` pins the `<details>` markup, the reduced-motion rule,
  the width table, and the list/detail consistency. The tests K-883 and K-886 changed to encode
  the animated panel are updated back to the spec's behaviour in a separate
  commit.
