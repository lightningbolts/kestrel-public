# 0852 A failed vote is not a passage

## Context

Older rows that came through Open States carry the `passage` class on motions that failed, and
the `failure` class on a failed motion to kill (measured by a dry run of `restage` on
2026-12-22). The stage machine (decision 0848) trusted the class, so a bill the chamber killed
could be revived as passed:

- New Hampshire HB 113 (2023-2024): "Inexpedient to Legislate: MA VV 01/03/2024 HJ 1 P."
  (`failure`) killed it; the same day "Ought to Pass: MF DV 178-195 01/03/2024 HJ 1 P. 87"
  (`committee-passage-favorable`, `passage`) revived it. HB 1199, CACR 17, SB 165, and HB 1683
  carry the same failed `Ought to Pass` wording.
- Virginia HB 1220 (2024-2025): "Read third time and defeated by House (49-Y 50-N)"
  (`reading-3`, `failure`) killed it; "VOTE: Passage (49-Y 50-N)" (`passage`) revived it.
- New Hampshire "Inexpedient to Legislate: MF ..." (`failure`) means the motion to kill failed,
  so it was never a death; the old class still killed the bill.
- New Hampshire HB 1000 and HB 1001 (2023-2024): after the 2024-02-15 death, a row dated
  2024-04-23 says "Introduced 01/03/2024 and referred to Legislative Administration ..."; its own
  text cites a date before the death, yet it revived the bill.

These must keep reviving: NH HB 1115 (`Inexpedient to Legislate: MF ...`, then a real
`Ought to Pass: MA ...` and the Senate referral), VA HB 1266 and HB 1053 (a real passage after
a defeat), and Alaska HB 39 ("(H) RESCIND ACTION (FAILED) AM 5 PASSED Y21 N19" is an action on
the bill, not a failed passage of it; the bill was enacted).

## Decision

1. **Read the text narrowly in the one stage machine (`pipeline/stage.py`).**
   - A **failed passage** is not a passage and not a death. `_failed_passage` matches only
     `^Ought to Pass\b.*\bMF\b` (New Hampshire's upper-case clerk code `MF` as a whole word
     after "Ought to Pass") or
     `^VOTE:\s+(?:[A-Za-z]+\s+)*Passage(?:\s+#\d+)?\s*\((\d+)-Y\s+(\d+)-N\b` with
     ayes not greater than nays (Virginia's recorded vote, with or without words such as
     "Block Vote" before "Passage"). `died` returns false, `_candidate`
     returns None and `_revives` returns false, so the action leaves the stage exactly where it
     was: it cannot pass, kill, or revive a bill.
   - **"Inexpedient to Legislate" with `MF` and not `MA`** is not a death. `_inexpedient_not_death`
     matches `^Inexpedient to Legislate\b.*\bMF\b` and not `\bMA\b`; `died` returns false,
     `_candidate` returns None and `_revives` returns false. A description with `MA` (motion
     adopted) still kills the bill.
   - **An introduction or referral citing a date before the death does not revive.**
     `_cites_date_before` reads `\b(\d{2})/(\d{2})/(\d{4})\b` from actions whose classification
     includes `introduction` or `referral-committee`; when a `_REVIVE_LATER` action is dated after
     the death, any valid cited date before the death blocks the revival. `acted_on` itself is
     not changed.
   - **Other states' wording is untouched.** Every new pattern is anchored at the start to the
     exact New Hampshire or Virginia clerk phrasing, the New Hampshire codes are upper-case
     whole words (`MF`, `MA`), and the Virginia pattern requires the exact `n-Y m-N` tally. No
     generic "failed", "fail", "MF", or "passed" scan was added. The Alaska HB 39 wording and
     other states' "failed", "Motion ... FAILED", or amendment texts do not match any of them;
     tests include the Alaska row and non-anchored text. The existing `failure` class and
     `Died ...` fallback rules are unchanged.

2. **Keep the quiet restage lookup consistent (`pipeline/commit.py`, `restage_bills`).**
   `_DEAD_REVIVABLE` mirrors the same narrow wording rules in SQL through one helper
   (`_failed_motion_sql(alias)`) and named parameters, so a last death action excludes
   the failed passage and failed kill wordings, a later reviving action excludes a failed
   passage, and a second branch selects dead bills whose only would-be death is a `failure`-class
   action with one of those wordings, so a bill whose only death was "Inexpedient to Legislate:
   MF" is found and corrected even with no later action. The left join keeps that branch
   reachable when no real death action remains. The walk in `state_from_actions` still decides
   the final stage, including the cited-date rule, so an old-dated later introduction is merely
   a candidate that walks back to dead and writes nothing. Dry-run counts and the actual pass
   use the same walk and agree. Chunking, no events, no deliveries, and `changed_at` unmoved are
   unchanged (decisions 0108, 0273, 0848).

## Consequence

- A bill killed by a recorded failed passage stays dead after restage and after a live fetch;
  the same failed passage after a death never revives it. A NH bill whose only "death" was a
  failed `Inexpedient to Legislate: MF` motion is corrected to the stage its earlier actions
  reach. HB 1000 and HB 1001 stay dead. HB 1115, VA HB 1266, and VA HB 1053 still pass, and
  Alaska HB 39 is unaffected.
- No migration. `make check` and the stage and restage tests pass; the restage tests cover the
  exact rows, dry-run counts equal to the walk, idempotency, no events or deliveries, and
  `changed_at` unchanged.
