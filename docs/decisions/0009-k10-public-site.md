# 0009 Public site, district finder, and civic pages

- Date: 2026-11-20
- Task: K-10

## Context
K-10 builds the public routes in spec section 17: the home page, the district finder, representative profiles, public bill, vote, committee, and hearing pages, civic tools, and the page for organizations. Spec sections 8 and 17 name the Census Geocoder and a PostGIS check, but they leave these points open:

- which source wins when the two disagree
- what the finder keeps
- how civic links are filled
- how caching works
- how the geocoder is called from Workers

## Decision

### District finder
- **The geocoder runs first, and PostGIS decides.** An address goes to the Census Geocoder `geographies/onelineaddress` endpoint with benchmark `Public_AR_Current`, vintage `Current_Current`, and layers 54, 56, and 58. The parser finds those layers by name, not by number. The returned point is then checked against `core.districts` for the map in effect that day.
  - Where shapes are loaded for a chamber, our own answer is used, even when it finds no district.
  - The geocoder's code fills a chamber only when no shapes are loaded for it.
  - The geocoder's code is kept beside ours as `censusCode` to make disagreements visible.
- **The map date is today.** The geocoder serves the newest maps: the 120th Congress and the 2026 legislative districts. The members elected under those maps take office in January 2027, so until then the finder uses the maps currently in effect.
  - Texas is the visible case. Its 2025 congressional map gives a different district for three of the five test addresses.
  - The 50 test addresses agree between the geocoder and PostGIS on 2027-01-15.
- **When the geocoder is down,** the reader can share the device location (the browser geolocation API), and that point goes to PostGIS alone.
  - A map pin drop waits for a decision on a free map-tile source, which K-11 needs anyway.
  - A missing User-Agent counts as "down", so the site never calls the geocoder without the rule 13 header.
- **Only district codes are kept.** The cookie `kestrel_districts` holds `wa|congress:WA-7|upper:34|lower:34`, is httpOnly and lax, and lasts one year.
  - The address is posted in the body of a server action. It is never put in a URL, logged, or stored. Error messages drop the request URL because it contains the address.
  - This is why request-time geocoding does not write `ingest.raw_objects`: rule 3 covers ingestion fetches, and storing the payload would store the reader's address.
- **The fixture User-Agent follows decision 0003.** The fixtures were recorded on 2026-11-20 without `KESTREL_BOT_DOMAIN` and `SCRAPER_CONTACT_EMAIL` set. The recorder (`scripts/fixtures/record_census_geocoder.py`) therefore sent the decision 0003 recording User-Agent. It sends the rule 13 form whenever both variables are set.
- **The web app needs `KESTREL_BOT_DOMAIN` and `SCRAPER_CONTACT_EMAIL` as Worker variables.** Until they are set, address lookup reports the geocoder as unavailable, and the page offers the location button.
- **No rate limit beyond the public one.** The finder sits behind the 120-per-minute IP limit that every public route has. The geocoder publishes no limit, and it has no robots.txt (404 on 2026-11-20).

### Pages
- `/reps/[id]` permanently redirects to `/people/[id]`. Section 17 names both, and one profile page avoids two copies of it.
- **Civic links come only from `core.civic_links`, which is entered by hand.** A pattern may hold `{bill}` (the base number), `{session}` (the session identifier), or `{hearing}` (the hearing's source key).
  - A missing value or a non-https result gives no link, and the page says no link is on file.
  - The table is empty today, so the owner must enter the Washington comment form, the CSI sign-up, and the voting links.
- **No CDN caching.** Every public page renders dynamically and sends no shared-cache header. The bill, hearings, reps, and civic pages read the district cookie, and a shared cache would show one reader's legislators to the next. Purge-on-event caching for the cookie-free pages can follow once traffic needs it.
- **The "contact your legislator" drafter is deferred.** It needs a language model provider, a signed-in user, and a daily limit (rule 18). For now the pages show each member's phone, email, and office from `core.people.contact`, plus the official comment form.
- The vote and committee pages are the shared pages. Their seat charts and district maps come with K-15 and K-11.

## Consequence
- The K-10 Done-when test (`apps/web/test/district-finder.test.ts`) is data-driven.
  - A database with TIGER shapes checks all three districts of 50 addresses in 10 states against PostGIS. Locally all 10 states were checked.
  - A database without shapes (CI) checks the geocoder path only. Synthetic shapes in the open Pacific still test the PostGIS lookup, the map date, the fill rule, and member lookup.
- `make check` now runs `scripts/checks/no_mock.py`, which fails on `source: 'mock'` in web app code outside tests (rule 10).
- `/` is now a public route. The auth sweep's "no route file" case uses `/nowhere` instead.
