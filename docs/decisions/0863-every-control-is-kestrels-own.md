# 0863 Every control is Kestrel's own, never the browser's stock one

- Date: 2026-12-22
- Task: K-964

## Context

On 2026-12-22 the owner found the browser's stock macOS dropdown on /for-organizations and asked,
word for word: "Make sure EVERY COMPONENT uses the kestrel themed, not default stock." Design spec
section 2 already ruled out native dropdowns, but five `<select>`s had slipped back in (the
organization page's position demo, the home map's legislature picker, the two lobbying filters and
the upgrade prompt's billing interval), the AI model field used a `<datalist>`, check boxes and radios
were the browser's own boxes tinted by `accent-color`, sliders, progress bars and file buttons were
the system's, about 50 elements showed the system tooltip from their `title`, and a refused submit
showed the browser's "Please fill out this field" bubble. The owner also asked that this change looks
only: no behaviour, names, values, form fields or no-script support may change.

## Decision

1. **Menus.** The five selects are `MenuSelect`. The demo's wears the position menu's look (the grade's
   mark on the button, each grade with its help line). The home map's is controlled: `MenuSelect` takes
   an optional `value`, so a click on a state sets it, and Escape on the map (when the menu has not used
   the key itself) clears the choice and returns focus to it. `name` is optional for a menu that posts
   nothing. Every name and value posts as before, and without scripts the native stand-in of decision
   0067 still submits them. The lobbying fields are no longer `<label>`s around the control, since a
   click on an option would have reached the button through the label; their captions stay.
2. **Suggestions.** `SuggestField` is a combobox in the address box's popover (menu card, rounded rows,
   sliding highlight). It filters the provider's model list as the reader types and keeps any typed
   text, as the datalist did.
3. **Native elements, restyled.** `app/styles/themed.css` (imported before the utilities) draws check
   boxes and radios (`appearance: none`, 16 px, `--line-strong` rim, navy fill with the check in the
   raised color, the dash when mixed, the dot for a radio, hover, focus outline, disabled; the system's
   own under `forced-colors`; `print-color-adjust: exact` in print), range sliders (a 4 px track and a
   navy knob, through both the WebKit and the Firefox parts), progress bars (a navy fill in a `--track`
   groove; an unknown amount sweeps), file buttons (the plain pill) and a date field's parts. The
   browser's margins and sizes stay, so no row moves. Sliders a component draws itself (the map's time
   range, the home map's year) keep their rules.
4. **One tooltip.** `OwnControls` in the root layout shows one bubble for every `title` and SVG
   `<title>`: after a mouse rests 400 ms, or when the keyboard focuses the element. It is two parts.
   `lib/titleAside.ts` runs from the start and only sets a title aside while a mouse is on its
   element, so the browser draws nothing of its own; `lib/tips.ts`, loaded on the first hover or
   focus, draws the bubble for whatever the mouse is on when it arrives. Every other reader of a title
   keeps working (K-964 review, 2026-12-22):
   - Parts that draw their own bubble are left alone (`OWN_TIPS`: `[data-seat]` for the seat charts
     and district maps, `.gantt-plot` and `.gantt-axis` for the Gantt chart, `[data-tip]` for the
     header), so `GanttView` still finds `[title]` to open a bill and draw its tip, and a seat shows
     one bubble. A survey of apps/web found no other code that reads `[title]`, `getAttribute('title')`
     or an element's `.title`, and one stylesheet rule, `abbr[title]`, which `abbr[data-k-title]`
     repeats.
   - While aside, the text stays with assistive technology: as the element's `aria-label` when the
     title was its name (an element whose role does not take its name from its content, or one with
     no text), otherwise as its description through `aria-describedby` and a hidden span. Both are
     taken away exactly when the title goes back.
   - The title goes back as React's current props have it, never from the saved copy for an element
     React owns, so a title React removed or changed meanwhile is never restored over its update.
   - A keyboard focus never touches the attribute.
   The bubble is a manual popover, so it shows over a dialog; it stays in the window; it moves from
   one element to the next; Escape hides it; it is skipped when its text is the element's own text
   shown in full; and it hides at once over a part with its own bubble, so two never show.
5. **Field errors.** `lib/fieldErrors.ts` listens for `invalid` and, unless the page's own handler
   cancelled the event (the sign-in form words its own), cancels it and writes the browser's message
   under the field as the site's error line (`.error.field-help`), linked by `aria-describedby`, and
   focuses the first refused field. The line goes when the field is edited or becomes valid. It never
   submits, never stops a submit, and never changes what is valid.
6. **The guard.** `test/k964-stock-controls-guard.test.ts` fails on any `<select>` outside `MenuSelect`
   and `MultiMenuSelect`, any `<datalist>`, any date field outside `DatePick`, a `createElement` of
   either, and `window.alert`, `confirm` or `prompt`. On origin/main it listed the five selects and the
   datalist.
7. **A new stylesheet.** K-795's test kept `app/styles` to its files; the owner asked for this one by
   name, so the two tests that list the files now list `themed.css` (their own commit).

## Consequence

- Page weight, measured from `next build` (every script file a page loads, gzip -9), against origin/main
  on 2026-12-22 after the review fixes: `/lobbying` +5.8 KB and `/for-organizations` +5.9 KB (each now
  loads `MenuSelect`), `/` +5.2 KB, a bill page, `/people` and a vote page +1.9 KB, `/rules` and
  `/bills` 1.0 KB lighter. About 1.9 KB is on every page: the field errors and `lib/titleAside.ts`,
  which must run before the first hover so the browser's own tooltip never shows. Before the review
  the tooltip's part was all lazy (+0.8 KB a page), but a slow load then let the stock tooltip through.
  `MenuSelect` reads the toggle guard from `window.__kToggle` with a type-only import, which keeps
  `lib/toggleGuard`'s head script text out of every page with a menu.
- Firefox still opens its own calendar on a date field: it gives a page no way to hide its calendar
  button, so `DatePick` leaves the native picker there (decision 0700). The field itself is styled.
- Without scripts every native control looks and behaves as before this change, except that check
  boxes, radios, sliders, progress bars and file buttons take the site's look, which is CSS only.
- `MenuSelect` closes when Tab or focus leaves it, as a native select does, for every menu that uses
  it (K-964 review).
- Found by the width check and fixed: the topic alert examples on the alert settings ran 97 px past a
  320 px window (already on main); they now wrap.
