# 0945 The bulk bar waits until the reader is done ticking

- Date: 2026-12-26
- Task: K-1091. Amends decision 0817 (the bar floats at the foot of the window once a bill is ticked).

## Context

Ticking a bill low in the window raised the bar over the next row's box, so a second click in the same column landed on the bar. The owner approved holding it back.

## Decision

1. The first bill ticked with a mouse does not raise the bar while the pointer stays in the column of boxes. It rises when the pointer leaves the column or the window, or a key is pressed.
2. A tick by touch, the keyboard or the box that ticks every row raises it at once, as before.
3. Once up, it stays until nothing is ticked.

## Consequence

A reader who ticks one bill and keeps still does not see the bar until they move. Its actions are elsewhere on the page, so reaching for one always shows it.
