# 0955 The Kestrel logo

- **Task:** K-1170
- **Date:** 2026-12-26

## Context

The site had no logo: headers said "Kestrel" in the serif, and the tab icon was a drawn letter K. The owner asked for a logo, chose a heavy K whose arm is a wing and whose upright is notched on its inner edge, and chose the "Lit tile" version for the tab icon.

## Decision

- **Header.** The mark stands before the word "Kestrel" in every header, public and signed in, and on the two pages answered as plain HTML (the sign-in page and the connection consent page). It is one flat color, `--navy`, so it follows the light and dark themes. It is 22 px tall, and its two feather cuts are drawn about 40% wider than in the large logo so they stay clear at that size (the owner asked for feathers at every size).
- **Phones.** At 500 px and below the public header has no room for the mark and the word, so the mark stands alone at 32 px wide in a 44 px tall target. "Kestrel" stays the link's accessible name.
- **Tab icon.** `app/icon.svg` is the mark, with one feather cut because two blur together at 16 px, on a rounded navy tile with soft gradients, the same file in light and dark. The gradients are the owner's exception to the "no decorative gradients" rule (AGENTS.md section 8), for this icon only.
- **Workspace line.** The mark makes the brand 34 px wider, so the bar's first link, and the page under it where the sidebar passes the brand (decision 0941), start 112 px after the brand's left edge instead of 91 px (`--brand-step`). The space before that link is about 15 px, not 28 px, so a list with a Client column still fits.

## Consequence

The brand still starts at the same place on every page, and the header's shared parts still hold still between the public site and a workspace. Nothing else on the site may use a gradient because this icon does.
