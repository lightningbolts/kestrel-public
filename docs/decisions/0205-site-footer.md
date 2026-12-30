# 0205 A site footer, and Civic tools and For organizations on the home page's panels

- Date: 2026-11-27
- Task: K-162

## Context

Design spec section 2 called for "one footer line on every page": a source sentence, links to the
crawler page and data health, and the color scheme switch. The owner reviewed the live site and
said "we still don't have a footer". The owner also said the Civic tools and Kestrel for
organizations pages need the same containers as the rebuilt home page (decision 0153), where every
panel is a full-width section with a head and a box. Both pages drew their parts as bare headings
over loose text and definition lists. Design spec section 2 limits boxes to tables and tools; the
owner's word overrides it for these two pages.

## Decision

- **One site footer on every page** (`SiteFooter`): four link columns (Legislatures: Bills,
  Hearings, Recent floor votes, Dashboards, Executive orders; People: Your legislators, Find by
  address, All legislators; Take part: Civic tools, Kestrel for organizations, Your workspaces;
  Data: About our crawler, Data health), then a rule, the data statement, the owner line ("Kestrel
  is owned and run by Click Platforms LLC."), and the color scheme switch. Every link is a page that
  exists; there is no votes index, so "Recent floor votes" goes to the home page's votes panel.
  The footer sits on the surface color under a 1 px rule, at the wide page width. At 640 px and
  below the columns fall to two and the bottom row stacks.
- **Every page ends with it.** The public and workspace layouts and the workspace picker already
  rendered the footer. The pages outside those layouts (data health, sign-in, sign-up, invitations,
  unsubscribe) now each have a one-line layout (`FooterLayout`) that renders the page and then the
  footer.
- **Civic tools and Kestrel for organizations use the home page's panels.** Each part is a
  `Section` (the 22 px serif head with an optional note or link on the right) over a padded box at
  the page's full width: on Civic tools, Contact your legislators, Testify or comment (with a link to
  the hearings), Voting, How a bill becomes law (the stages in two columns on a wide page), and
  Deadlines (the cutoff table); on For organizations, What the workspace adds and Plans (the three
  plans in one box, still separated by rules, with the pilot note on the head's right). The For
  organizations lede keeps an 820 px reading measure, as the home hero's words do. The content is
  unchanged.

## Consequence

- The footer is the only place that lists Data health and Executive orders from every page; a new
  public section adds itself to `FOOTER_COLUMNS`, and `apps/web/test/site-footer.test.tsx` fails on
  a footer link to a page that does not exist.
- The footer's words are short labels and the existing source sentence; the owner line is new copy
  for the owner to confirm.
