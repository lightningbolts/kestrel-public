# 0514 Menus outrank panel list rules, and every menu change keeps the reader's place

- Date: 2026-12-04
- Task: K-461

## Context

On a workspace bill page, the Edit position menu's options sat against the menu's left edge and their help lines ran past its right edge. Panels style their own lists (`.aside ul { padding: 0 }`, `.aside li { padding: 4px 0 }`, and others like `.panel-list li` and `.rep-card li`). Those rules have the same weight as the menu's `.sel ul` and `.sel li` and come later, so they win, and any menu placed inside such a panel loses its padding.

On the workspace dashboard, two menus that submit on change (the Legislature filter and the district map layer) sat in plain `<form method="get">` forms. Each choice reloaded the whole page and left the reader at the top. The legislature and bill type switches on the public dashboards used `next/form` without `scroll={false}`, which also scrolls to the top. The design spec (section 2) says a view change never moves the page.

The trend panel's Daily counts table still sat in a bordered `details.box`. Every other workspace table had been made flat in the redesign (K-377), with cells that start at the panel's edge, so this table's first column ran into the box border.

## Decision

1. The menu's box rules (`.sel ul`, `.sel li`, the help line, and the upward placement) carry `:not(#_)`, which gives them an id's weight without `!important`. No panel's list rule can reach into a menu wherever it is placed. A menu is as wide as its longest option, up to 360 px and the window less 16 px, and long help lines wrap inside it.
2. A menu that submits on change uses `next/form` with `scroll={false}`. A plain GET form is allowed only when its own `onSubmit` handles the change. A `next/form` without `scroll={false}` is allowed only when its action jumps to an anchor on purpose (the version comparison's `#diff`).
3. In the workspace, a disclosure is `details.more`, as flat as the tables, with its toggle on the table's first column.

## Consequence

`apps/web/test/k461-menus-scroll.test.ts` fails on a plain menu rule that sets padding or margin, on a list rule with an id's weight, on an auto-submit menu in a plain GET form, and on a `next/form` that scrolls to the top without an anchor.
