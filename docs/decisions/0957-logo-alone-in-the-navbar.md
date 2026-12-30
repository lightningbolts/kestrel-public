# 0957 The logo stands alone in the navbar

- **Task:** K-1171
- **Date:** 2026-12-26

## Context

Decision 0955 put the Kestrel mark before the word "Kestrel" in every header, and the mark alone at 500 px and below. The owner found the word redundant beside the mark.

## Decision

- Every header, public and signed in, shows the mark alone at every width, at the size phones already had: 32 px wide in a 44 px tall target.
- "Kestrel" stays in the link, drawn at no size, so a screen reader still names it.
- The bar's first link starts 60 px after the brand's left edge (`--brand-step`), the mark and the bar's 28 px gap, instead of 112 px.
- The two pages answered as plain HTML (sign-in and connection consent) have no navbar and keep the word beside the mark.

This replaces the header, phone and workspace line parts of decision 0955. The tab icon does not change.

## Consequence

At widths where a workspace page starts under the bar's first link (decision 0941), it starts 52 px further left, so the content has that much more room. The tighter gaps at 641 to 700 px are gone, because both headers fit without them.
