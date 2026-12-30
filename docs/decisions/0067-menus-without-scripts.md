# 0067 Themed menus that work without scripts

- Date: 2026-11-22
- Task: K-56

## Context

`MenuSelect` (design spec section 4, Select) keeps its value in a hidden input and draws its options
only after a click, in script. With scripts off, the list never opens, so a reader cannot change
any filter on `/bills` or `/people`, although decision 0044 says the bill filters work through a
plain GET form without scripts. A review of PR 82 (K-55) found the same on the new Topic menu.
Decision 0048 worked around it for the committee pickers with a `<noscript>` list of links, and the
people sort menu copied that, but the bill filters had nothing.

Design spec section 2 rules out native browser dropdowns, in favor of the themed select.

## Decision

1. **A native select until hydration.** On the server, and on the client until the page hydrates,
   `MenuSelect` renders its closed button (which only sizes and draws the box, out of the tab order
   and hidden from assistive technology) with a native `<select>` of the same name, options, and
   value laid over it (`.sel-native`: absolute, filling the button, no border or background of its
   own, the button's font and padding). Once hydrated it renders the themed menu and the hidden
   input, as before. `useSyncExternalStore` tells the two apart: false on the server and while
   hydrating, true after, and true at once for a menu mounted by a client navigation.
2. **Same box, no shift.** The button under the native select is the same element in both states,
   with the same sizing cells (decision 0049), so the control keeps its width and its 36 px height
   when the themed menu replaces the native one. Only the closed button's current label is hidden
   while the native select shows its own.
3. **One control per name.** The native select carries the name only before hydration, and the
   hidden input only after, so a form never sends a name twice (`parseBillFilters` takes the first
   value). A value not among the options (a sponsor outside the menu) becomes a first option under
   the placeholder, so submitting the form keeps it.
4. **The native look stays closed.** The closed control looks like the themed one in both states.
   The browser's own option list appears only to a reader without scripts (or one who opens a menu
   before the page hydrates). That reader had no way to choose at all, so this is the exception to
   design spec section 2, not a second style.
5. **A submit button for every menu form.** A native choice submits nothing by itself, so a form
   whose menus submit on change gets a `<noscript>` button: Show for the people committee filter and
   the voting record's session, Sort for the people sort. The bill filters get Apply filters in the
   form, and the bill sort menu, which sits over the list outside the form, joins the form by its
   `form` attribute (`MenuSelect`'s new `form` prop) with a Sort button beside it. The hidden `sort`
   input inside the form goes, since the sort menu now carries the name. Forms that already have a
   submit button (people search, the seat chart's Show, version compare) need nothing new.
6. **The link lists go.** The committee pickers' and the people sort's `<noscript>` link lists
   (decision 0048) are replaced by the native select and button, so a reader without scripts sees
   one control, not two.

## Consequence

- Every `MenuSelect` in the app, workspace forms included, now submits its value without scripts.
- The K-40 test that asserted "no `<select>`" now asserts the native select and one control named
  `committee`. `test/menus-no-js.test.tsx` checks the server markup and that a plain GET submit of
  the bill filter form parses back to the same filters.
- Not fixed here: routes with a `loading.tsx` stream the page into a hidden element that an inline
  script reveals, so a browser with scripts off shows the loading skeleton instead of the page. The
  menus are ready for that reader once those routes render without the skeleton.
