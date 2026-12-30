# 0437 A lone "not voting" label that equals the not-voting casts is its own label

## Context

K-352 (decision 0423) made a `not voting` count a combined bucket when the source prints no
present, excused or absent label: it must equal every cast other than aye and nay. K-354
(decision 0425) stores the Texas House journal's tally exactly as printed, `{"aye", "nay",
"not voting"}`, where "not voting" is "Present, not voting". The journal lists absent and excused
members by name with no count of their own. So a Texas House roll call with absent members failed
`counts_match` (HB 491: not voting 1, but 1 not voting + 9 excused + 8 absent = 18). Both changes
merged on 2026-12-01 and main's CI failed in `test_k354_tx_journal_*`.

## Decision

`counts_match` accepts a lone `not voting` label (no other label besides aye and nay) when it
equals either the combined bucket (decision 0423) or the not-voting casts exactly. `other` stays
combined only. Aye and nay still match exactly, and a count that fits neither reading fails.

## Consequence

- Texas House journal roll calls match as decision 0425 intended; no stored counts change shape.
- A source whose `not voting` covers absent and excused members (Florida, K-352) still matches.
- A vote whose `not voting` count equals only its not-voting casts while other uncounted casts
  exist now matches where decision 0423 alone would flag it. Both readings are ones the sources
  use, and the aye and nay counts still have to agree.
