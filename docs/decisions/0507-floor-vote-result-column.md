# 0507 The floor vote tables give the result its own column

- Task: K-451

## Context

The home page's recent floor votes and the /votes list showed the result word right after the linked motion, in the Motion cell ("On the Motion to Proceed S.J.Res. 204 Failed"). The owner asked for a separate Result column. The spec says how a result looks (a word in `--ok` or `--bad`) but not where it sits in these two tables, how the column collapses on phones, or how wide it is.

## Decision

- Both tables have a Result column between Motion and Aye and Nay, headed "Result", like the legislator's vote record (`VoteRecord`). The cell holds the same word and class as before; the motion alone links the roll call. A vote with no stored result has an empty cell, and no new words.
- On phones both tables keep the `.t.log` layout: the result is one of the short cells on the line above the motion (date, legislature or chamber, bill, result), keeping its own color and weight, and an empty cell is hidden by the existing `td:empty` rule. No phone rule is added.
- The cell uses the shared `.col-result` class. The /votes list sets it to 8rem on desktop and 6.5rem from 641 to 1024 px, and its tablet `min-width` rises from 48rem to 54rem (decision 0402), so Motion keeps the room it had. The loading skeleton for /votes gains the column.

## Consequence

The result reads at a glance down its own column, and the motion text is never mistaken for part of the outcome. The K-330 test that read the tablet floor as 48rem now reads 54rem.
