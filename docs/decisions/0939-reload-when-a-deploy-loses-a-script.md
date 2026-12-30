# 0939 A page that loses its script during a deploy loads again

- Date: 2026-12-26
- Task: K-1081. Extends decision 0657, which left skew protection off.

## Context

While a deploy went out on 2026-12-26, a list page came from the new version and its layout script from the old one, which answered 404. React replaced the page with "Application error: a client-side exception has occurred". A reload worked seconds later. Every deploy can do this to anyone opening a page at that moment.

## Decision

1. **A `<head>` script reloads the page** when one of Kestrel's own scripts or stylesheets fails to load before the page has hydrated: at most three times for one address in a minute, after 0.4, 2 and 5 seconds.
2. **Never a page in use.** Once the page has hydrated it does nothing, because a reader may have typed something. It also does nothing when the reader is leaving or offline.
3. **If it still fails,** `app/global-error.tsx` says that the page did not load and offers to load it again, in place of the bare line from Next.js.
4. **Skew protection stays off,** for the reasons in decision 0657.

## Consequence

- During a deploy a page may take a few seconds longer and flash once, but it opens.
- A tab opened before a deploy that asks later for a script the new version no longer has is not covered by this.
