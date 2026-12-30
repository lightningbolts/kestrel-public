# 0455 The search dialog, menus, and the sign-in and account pages in the redesign

- Date: 2026-12-02
- Task: K-384. Builds on decision 0447 (the shared look); keeps decisions 0041 (search and keys),
  0120 (the Menu), 0132 (the alert bell), 0157 and 0411 (the account page).

## Context

The Controls board draws the search dialog (with results and before typing), the Keyboard shortcuts
dialog, and the open menus: Session, Stage, Position with its toast, Follow in, the address
suggestions, check boxes, closed menus, and the Chamber switch. K-377 already gave the menus, fields,
check boxes, segmented control, and toast the board's look on the shared classes. The sign-in,
sign-up, account, invitation, unsubscribe, health, For organizations, crawler, and error pages have
no board.

## Decision

1. **Dialogs.** Both dialogs are the board's 680 px card: no rule, 16 px corners, the deep shadow.
   The search field row is 60 px with an 18 px glass; result groups are told apart by their heads
   and space, not rules; a result row is rounded, and the chosen one sits on `--sunk` without the
   old navy side bar (the fill alone marks it, as on the board); a bill number is in the ink, the
   match in bold ink, and the title one line with an ellipsis that wraps at 900 px and below. The
   keys dialog has the serif heading and a quiet Close on one line, then a ruled row per shortcut,
   18 px in from the edge. The board's one-off sizes (12.5, 13, 14, and the heading's 19 px) take the
   nearest size on decision 0447's scale (small, control, and lede), since every font size is a
   token. Close stays a visible button in the field row: the board shows an `Esc`
   key there, but Close is today's control for touch and pointer readers, and Esc still works.
2. **Menus this task owns.** The address suggestions and the alert bell's panel take the menu card
   (14 px corners, the menu shadow, rounded rows, the chosen row on `--sunk`). The bell's base rules
   stay in `workspace.css`; `controls.css`, which loads after it, adds the card look, so no file
   outside this task changes.
3. **Header.** The Menu button moves between Search and Sign in, where the boards put it. The links,
   their order, and every control are unchanged; the Menu shows only below 1,120 px, so only there
   does the tab order change, to match what the reader sees.
4. **Pages with no board** take the boards' language with one set of area classes in
   `controls.css`: `ac-page` (sections 56 px apart), `ac-band` (a white band the window's width,
   drawn as decision 0451 draws `.pp-band`), `ac-flat` (a table without its box), `ac-empty` (an
   empty note as a rounded outline), `ac-dl` (label and value rows), `ac-features` and `ac-plans`
   (For organizations), and `ac-close` (a page's closing line). The sign-in, sign-up, invitation,
   and unsubscribe cards are raised with 18 px corners and no rule, the heading at the section
   size; the sign-in buttons and fields run the card's width. Every word, link, and control stays.

## Consequence

- No route, query, control, keyboard path, or word changes. The search dialog still has no bill
  text row (K-386 adds it).
- The board's Session, Stage, Position, and Follow in menus are drawn by shared components this task
  does not own (`FilterSelect`/`.sel`, `PositionMenu`, `FollowButton`/`.pick-menu`); K-377's rules
  already give them the card, rows, check, and help lines, so nothing here changes them.
- The comment over the header's narrow-width rule in `globals.css` still says "Search, Sign in, and
  Menu"; it should read "Search, Menu, and Sign in" when that file is next edited.
