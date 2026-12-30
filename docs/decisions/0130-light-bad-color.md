# 0130. Light `--bad` is plum, not maroon

## Context

Light `--bad` was #9F1D1D, a dark maroon. It colors "Failed" and "Not adopted" results and form
errors. AGENTS.md section 8 and design spec section 3 reserve red for Republicans, and Neon's review
(UI test 2026-11-25, N-02) found that the maroon still reads as red next to party colors. Decision
0047 had already moved dark `--bad` to magenta #E879F9 for the same reason, which left the two
themes using different hues for one meaning. The owner asked for the best color.

## Decision

Light `--bad` is #86198F (plum), the light partner of dark magenta #E879F9, so both themes use one
hue for "failed".

- It is not red, blue, navy, green, amber, tan, or yellow, each of which has its own meaning.
- Text contrast: 7.37:1 on `--bg` #F4F2EE, 7.83:1 on `--surface` #FAF9F7, 8.24:1 on `--raised` #FFFFFF, and 6.99:1 on `--sunk` #EFECE7, all over the 4.5:1 text rule.
- The result is always written as words ("Failed", "Not adopted"), so color is never the only cue.

Design spec section 3 is updated to the new light value, with the owner's approval.

## Consequence

`apps/web/test/k87-bad-color.test.ts` checks the hue stays away from party red and blue, the
contrast on every light background, and that dark `--bad` stays #E879F9.
