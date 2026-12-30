# 0291 The compare menus compare on a choice, in place

## Context

On a bill's text page, "What changed" had From and To menus and a Compare button (decisions 0067 and 0099). The owner found three faults on 2026-11-28:

- The menus could name one pair while the panel showed another, until Compare was pressed.
- Compare jumped the page to the `#diff` anchor, so the panel moved.
- Each comparison added a history entry, so Back walked through comparisons instead of leaving the page.

A fourth fault was in the stylesheet: `.empty { margin: 0 }` came after the spacing classes, so the panel's box sat flush under the menus.

## Decision

- A choice in either menu compares at once. `CompareForm` replaces the address through the page's router, with no `#diff` and `scroll: false`. The step links already work this way (K-84).
- Without scripts the form is still a GET to `#diff`. Its Compare button sits in `<noscript>`.
- The spacing classes move to the end of `globals.css`, so they win over any component rule of the same specificity.
- While a comparison is being made, the page asks for it every 2 seconds for the first minute, then every 20 seconds. The worker answers a comparison in a few seconds.

## Consequence

The menus always name the pair on screen. The panel stays where the reader left it. Back leaves the text page. Any element with an `mt-*` or `mb-*` class now gets that spacing even where a component rule set its margin to zero.
