# 0961 The plan writes a topic's overall question and scale

- **Task:** K-1183
- **Date:** 2026-12-26
- **Changes:** decision 0960, where the only overall view was strictness.

## Context

Decision 0960 left a topic with either a strictness ranking or none. The owner asked for comparisons of other kinds, and for this to work on any topic, however broad or specific, with nothing written in code for particular topics.

## Decision

- The plan may carry `overall`: a question, a sentence on what puts a state higher, and 2 to 5 places from least to most, each with its label. The model writes all of it. Strictness is one possible answer, not a case of its own.
- Code fixes only the shape. It checks lengths and the number of places, and works out each state's place from its answers, each question counting the same, as before.
- A question says whether its answers run from less to more ("order") or are different kinds ("kinds"), such as which body decides. Kinds are drawn in five hues, `--map-k1` to `--map-k5`, that show no order. They were checked for color-blind readers against each other on the map's land in both themes, and stay clear of the party, support and oppose colors. They do not count toward the overall place, which needs two questions with an order.
- A plan holds up to five questions, or four beside an overall one: five tabs are the most the control fits.
- The model leaves it out when the questions measure unlike things. A question that cannot be drawn is dropped and the separate questions stand.
- `LAW_VERSION` stays `l2`. A stored plan with the older `strict` clause still draws the strictness view it was read for.

## Consequence

The quality of the overall question depends on the reader's model. The page never depends on it: the separate questions are always there.
