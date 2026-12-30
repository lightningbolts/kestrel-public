# 0943 A visit that says it came from a Kestrel page must have the cookie that page set

- Date: 2026-12-25
- Task: K-1085. Adds to decision 0942.

## Context

With decision 0942 live, the scraper kept the cookie through the round trip and was served. In a 38-second
sample, 293 of the 295 visits without a cookie said they came from another Kestrel page (`Referer`, or
`Sec-Fetch-Site: same-origin`). Every Kestrel page sets the cookie, so a browser cannot do that. The law
pages it was served took 10 seconds at the median, each holding a database connection.

## Decision

- Such a visit to a checked page is refused with a 403, before the app or the database.
- The refusal sets the cookie and links to the page asked for, because a person can cause it once: from a
  tab opened before the cookie existed, or after clearing cookies.
- Everyone else without the cookie still takes the round trip of decision 0942.

## Consequence

A scraper that also stops claiming a Kestrel page, or that comes back with the cookie, gets through. The
site's own cost per law page is the next thing to lower.
