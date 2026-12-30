# 0133 Address suggestions: Photon as you type, Nominatim and Photon on a failed submit

## Context

The district finder and the national map's search send the reader's line only to the Census
one-line geocoder (spec sections 8 and 17, decision 0101). The geocoder has no autocomplete and
finds nothing for a street line with no city, state, or ZIP code. On 2026-11-25 the owner typed a
street line with no city into "Find my legislators", got "The Census Bureau could not find that
address. Add the city and state or ZIP code, or use your location.", and asked for
recommendations instead.

Spec section 8 says the old site used Nominatim and that v2 uses it "only as a fallback". The
spec names no autocomplete source.

The sources, checked on 2026-11-25:

- **Photon** (photon.komoot.io, run by komoot on OpenStreetMap data): free, no key. Its terms:
  "You can use the API for your project, but please be fair - extensive usage will be
  throttled." Type-ahead search is one of its documented features.
- **Nominatim** (nominatim.openstreetmap.org, the OpenStreetMap Foundation's server): free, no
  key. Its usage policy allows at most 1 request a second, needs an identifying User-Agent,
  requires results to be cached, requires attribution, and forbids autocomplete.
- Both hosts' `robots.txt` disallow the API paths for every agent (`Disallow: /` on Photon;
  `/search`, `/reverse`, `/lookup` and others on Nominatim). That conflicts with AGENTS.md rule
  12, in the same way `wslwebservices.leg.wa.gov` did in decision 0003.

## Decision

1. **New keyless source: Photon.** Approved by the owner's request for recommendations on
   2026-11-25. It serves suggestions as the reader types, and is one of the two fallbacks on
   submit. It is called only from our server (`POST /api/address-suggestions`, a public route
   with the per-IP public rate limit, rule 17), never from the browser, so the reader's IP and
   keystrokes reach no third party. The line travels in the POST body, never in a URL, so it
   stays out of URL logs and the browser's history and cache. The box asks after 4 characters and a 300 ms pause, at
   most 5 suggestions, US houses and streets only (`layer=house&layer=street`, then
   `countrycode` US or PR), biased to the state the reader is viewing (the same state 0101
   adds for the Census geocoder) with `lat`, `lon`, `zoom=7`, and `location_bias_scale=0.3`,
   or to the middle of the country at `zoom=4` when no state is known. Suggestions in that
   state come first.
2. **Nominatim as the fallback, once.** When the Census geocoder finds nothing on submit
   (`no_match` or `incomplete`), the server asks Nominatim once and Photon once, merges them
   (Nominatim first, one per address, at most 5), and the reader sees "did you mean" choices.
   Only when both find nothing does the finder show its error. Nominatim never sees a keystroke.
   Each Worker isolate spaces its Nominatim requests 1 second apart; the fallback runs only on
   a failed submit, so isolates rarely ask at once. If traffic ever makes that matter, a
   Durable Object can hold one shared slot.
3. **robots.txt.** On 2026-11-25 the owner, Kairui Cheng, decided that the `robots.txt` of
   photon.komoot.io and nominatim.openstreetmap.org does not apply to Kestrel's use, as in
   decision 0003. Both hosts are documented public geocoding APIs whose own usage terms allow
   this use. `kestrel_ingest.http.ROBOTS_EXCEPTIONS` names both hosts and this file, for
   recording fixtures. Every other host's `robots.txt` is still obeyed.
4. **Rule 13 User-Agent and caching.** Both calls send `Kestrel/<version> (+https://<domain>/bot;
   <contact email>)` from `KESTREL_BOT_DOMAIN` and `SCRAPER_CONTACT_EMAIL`, and are skipped when
   either is unset. Both answers are kept in the Cloudflare Cache API for a day, under a key that
   is a SHA-256 digest of the request URL, so the cache never holds the reader's line as a key,
   and a repeated line does not reach the source again. The route's own response is
   `cache-control: no-store`, so no browser or proxy keeps it. The route does one cache read or one
   fetch and parses at most 15 small features (rule 24).
5. **A picked suggestion.** Picking one fills the box with its full line (house number, street,
   city, state, ZIP code) and sends that line to the Census geocoder as before. If the geocoder
   still cannot match it, the finder and the map use the suggestion's own point for the
   PostGIS district check, the way a shared location or a dropped pin works, but only when the
   source matched that house. A suggestion built from a street match and the reader's typed
   number is marked not exact: its point is somewhere on the street, so it is never used for a
   district lookup, and the reader then sees the finder's error. A picked line never starts a
   second round of suggestions.
6. **Without JavaScript** the box is the same text field as before. A "did you mean" choice is a
   submit button whose value carries the line and the point (`osm|lat|lon|exact|line`), so it
   works without JavaScript too.
7. **Attribution.** The suggestion list and the "did you mean" list show "Address data ©
   OpenStreetMap contributors", as the ODbL and Nominatim's policy require.
8. **Privacy.** The line is not stored or logged: errors carry no URL, the route logs no query,
   and the cache key is a digest. The finder's privacy note and "How the lookup works" now name
   OpenStreetMap search.
9. The new wording was written by Neon (Gemini) and is applied verbatim.

## Consequence

A reader who types a street line alone sees full addresses to pick from before submitting, and
a line the Census geocoder cannot match gets close matches instead of a dead end. Two new
outside calls exist at request time, both keyless and both through our server. If Photon is
down or throttles us, the box simply shows no suggestions and the form still works. Fixtures
recorded once from the real sources (`apps/web/test/fixtures/address-suggest/`, by
`scripts/fixtures/record_address_suggestions.py`) cover public buildings and made-up text only:
the Washington State Capitol, Seattle City Hall, the White House, a street with no matching
house, and a line that matches nothing.
