# 0101 Address search: incomplete lines, a pick list, and the reader's state

## Context

The national map's search and the district finder both send the reader's line to the Census
one-line geocoder (spec sections 8 and 17). It finds nothing for a street with no city, state, or
ZIP code ("600 4th Ave"), and the reader saw only "No match for that address." It can also return
several places: "600 4th Ave, WA" matches six towns and "1 Main St, Springfield" matches six
addresses in four states. The code took the first one without saying so, so an incomplete line
could put the reader in the wrong district. The spec says nothing about either case.

## Decision

- **Incomplete line.** When the geocoder finds nothing and the line names no state and no ZIP
  code, the result is `incomplete`, and the reader is told to add the city and state or the ZIP
  code. A line that names a city alone is still sent: the geocoder can match it ("600 4th Ave,
  Seattle" does). A state counts only as the last part after a comma, or as a full state name at
  the end, so the street type in "100 Oak Ct" is not read as Connecticut.
- **The reader's state.** On the map, the state the reader has selected, the state of the
  selected district, the district map page's state, or the state under the middle of the map at
  zoom 5 or closer is added to a line with no state or ZIP code. On a bill page, the finder uses
  the bill's state the same way. Nothing else is added, and the line still goes only to the Census
  geocoder.
- **Several matches.** The reader gets a pick list of at most five matches, those in the reader's
  state first and the geocoder's order otherwise, with a line saying more exist when the geocoder
  named more than five. A match outside the reader's state is tagged "Outside {state}". On the
  map, a pick uses the point the geocoder already gave, so there is no second call. In the
  finder, a pick posts the geocoder's own form of the address back, and a match equal to that
  line is taken as the answer; the finder then has the geocoder's district codes, which it needs
  for kinds with no shapes loaded.
- **Match in another state.** When the map's single match is in a state other than the one the
  reader was looking at, the map still goes there and says so.
- The new wording was written by Neon (Gemini) and is applied verbatim.

## Consequence

A reader who types a street alone learns what to add instead of seeing a bare miss, and an
ambiguous line can no longer silently land in the wrong place. The pick list holds only what the
geocoder returned for the reader's own request; it is not stored, logged, or put in a URL. New
fixtures from the real geocoder (`apps/web/test/fixtures/census-geocoder/search/`, recorded by
`scripts/fixtures/record_census_geocoder.py --search`) cover a street alone, a city with no
state, a state with no city, and a city name shared by several states.
