# 0700: Date fields open the site's own calendar

## Context

On 2026-12-09 the owner found the date filters on the bill, hearing, and executive order lists unlike every other control. Each is a bare `<input type="date">`. Its calendar is the browser's own: Chrome draws it white with a blue chosen day, whatever the site's theme. Blue on the site means Democrats (AGENTS.md section 8). Every other menu on these filters is the site's own, with a navy choice. The field was also 128 px wide with 16 px sides, and the browser's calendar button left too little room, so "12/07/2026" showed as "12/07/202".

## Decision

- `components/DatePick.tsx` wraps each date field. Once the page's scripts run, it hides the browser's calendar button and puts the site's own beside the field. The button opens a calendar in the menus' panel style. The chosen day is navy, today has a navy ring, and other months' days are muted. It always shows six weeks, so its height never changes. Arrow keys, Home, End, Page Up, and Page Down move between days; Enter picks; Esc closes. Clear and Today sit at the foot.
- The native field stays the control. Readers still type dates into it, and the form still submits it. A pick sets the field's value and fires its input and change events, as the browser's calendar does. Each filter therefore applies a picked date through the same pause as before (decision 0624).
- With scripts off, before hydration, and in a browser that cannot hide its own button (Firefox), the native field is unchanged.
- The field's sides are now 12 px on the left and 34 px on the right, the button's room, so a whole date fits in the 128 px field. The wrapper, not the field, now carries the field's size in its row.

## Consequence

The three lists' date filters match the other filters in both themes. The calendar's date math lives in `lib/calendar.ts` and runs in UTC, so a reader's time zone never moves a day.
