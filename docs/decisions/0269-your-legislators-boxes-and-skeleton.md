# 0269 Your legislators: one box per legislator, and a skeleton at the page's width

## Context

Your legislators (`/reps`) is a narrow address form (the reading width) until the reader picks
districts, and full width with their legislators after. The skeleton (decisions 0068 and 0201)
took the narrow width and the form's shape from the table, so a reader with districts saw a narrow
form skeleton swap to a wide page. The district cookie is httpOnly (spec section 17), so no script
could tell which page was coming. The legislators sat in three columns with only a rule above each,
and the owner asked for each to be its own container.

## Decision

- The finder sets a second cookie, `kestrel_has_districts=1`, beside the district cookie, readable
  by a script, and clears it with the district cookie. It holds no district. The page renders a
  small client component that brings the flag in step with the district cookie, for readers who
  picked districts before the flag existed.
- With the flag set, a navigation to `/reps` shows a new skeleton shape, `reps` (a head with
  buttons, three legislator boxes in a row, then a table), at full width. Without it, the form
  skeleton at the reading width stands. The reader's flag wins over the width the tab last saw.
- Each legislator is its own box (`.rep-card`: the surface color, a 1 px line border, 16 by 20 px
  padding), three equal columns 16 px apart, one column at phone width. This replaces the 2 px top
  rule of design spec section 9's "three equal columns".

## Consequence

The skeleton matches the page in both states. The flag says only that a reader has picked
districts, which the page they then load says anyway; the districts themselves stay in the
httpOnly cookie.
