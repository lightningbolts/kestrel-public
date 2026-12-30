# 0638 Open the legend's details content on wider screens

## Context

K-604 (decision 0632) put the map legend in a `details` element so it folds under a "Legend" summary on phones. Above 640 px the element stays closed and CSS shows its body with `display: grid`. Current browsers (Chrome 131, Safari 18.4, Firefox 143 and later) hide a closed details' content through the `::details-content` pseudo-element with `content-visibility: hidden`, which the body's display does not override. In production the desktop legend was an empty card.

## Decision

Above 640 px, `.kmap-legend::details-content { content-visibility: visible; }`. The markup stays a closed details, so no client code decides the width.

## Consequence

The legend shows on tablets and desktops and folds on phones. A browser older than those versions hides a closed details' content in a way CSS cannot undo, so its desktop legend stays empty; those versions are over a year old.
