# 0648 The public header is solid over the compare bar

## Context

The public header is translucent over a blur of the page (decision 0447, K-433 decision 0491). The bill text compare bar sticks flush under it at `--sticky-top` (decision 0466) and is solid. On 2026-12-07 the owner saw "a brief sliver" between the header and the compare bar: redline text scrolling under the header showed through its lower edge, and next to the solid bar it read as a gap.

## Decision

On a page with the compare bar (`html:has(.diff-bar)`), the header's fill is the solid page color with no blur. Everywhere else it stays translucent.

## Consequence

The header and the compare bar read as one solid band while a reader steps through changes. The workspace bar was already solid and is unchanged.
