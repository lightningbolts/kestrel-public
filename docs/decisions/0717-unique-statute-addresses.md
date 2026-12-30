# 0717 One address per statute part

- Date: 2026-12-10
- Task: K-751
- Builds on: decision 0662 (a state code on the web with no per-state change), decision 0693
  (the tail index), and AGENTS.md rules 23 and 25.

## Context

A state law page's address was `/law/<abbr>/<SLUG_PREFIX>-<last word of the cite>` (decision 0662).
The last word is not unique. Every New York consolidated law ends in "Law", so all of them shared
`/law/ny/NY-Law`; every California code's "§ 1" shared `/law/ca/CA-1`; Maine's "tit. 1, § 1" and
"tit. 2, § 1" shared a last word, as did Massachusetts's chapters and Delaware's titles. About
260,000 parts in 24 jurisdictions had a link that opened another part.

`resolveCite` could only pick one cite for a tail (the exact cite, else the shortest cite ending in
that tail), so the other parts could not be reached at all.

## Decision

1. **A state cite's address encodes the whole cite.** For every code other than `wa` and `us`,
   `statutePath` builds `<SLUG_PREFIX>-<segment>`, where the segment is `+` followed by a
   reversible encoding of the cite:
   - A space becomes `_`. Every other byte outside `[A-Za-z0-9-.]` becomes `~` and two hex digits,
     so a literal `_` is `~5F`, `&` is `~26`, `§` is `~C2~A7`, `%` is `~25`, and so on.
   - The cite keeps the code's own prefix, so `Cal. Bus. & Prof. Code § 1` becomes
     `+Cal._Bus._~26_Prof._Code_~C2~A7_1`. The prefix could be dropped for a shorter address, but
     the address must be the same on a law page, which reads `core.statute_codes`, and on a bill's
     text page, which does not. Making it depend only on the cite (and its slug prefix, which the
     loader sets to the abbreviation in upper case) keeps every link to one part the same address.
2. **The encoding is path-safe and needs no URL decoding.** It contains no `%`, so Next.js's one
   decode of a route parameter, and the `decodeURIComponent` call `resolveCite` already made for
   the old addresses, both leave it unchanged. This is why a cite containing `_`, `/`, `&`, `§`,
   `,`, or `%` still round-trips exactly; percent-encoding would not survive the second decode,
   and turning a space into `_` without escaping a literal `_` would merge two different cites.
3. **A new address is one exact index probe.** `resolveCite` reads the segment's marker, rebuilds
   the cite, and runs
   `select cite from core.statute_nodes where jurisdiction_id = $1 and cite = $2`, which is the
   unique index `statute_nodes_jurisdiction_id_cite_key`. It reads no other index and no scan of
   the state's nodes. A removed node still resolves, because its page explains that the source no
   longer lists it.
4. **An old address still works.** A segment without a marker is the old `<cite tail>` address.
   `resolveCite` keeps the tail lookup exactly as K-713 and decision 0693 wrote it, so an old link
   resolves as before. A new-style segment that finds no stored cite also falls back to that
   lookup, so a typo or a stale address keeps the old behavior instead of a hard 404.
5. **The page redirects an old address.** After the cite resolves, the page compares its own
   address with `statutePath` of the resolved cite. When they differ, it calls
   `permanentRedirect` to the new address and keeps the `view`, `session`, and `mine` query
   values. A new-style address that resolves does not redirect. Washington and the U.S. Code skip
   this check and keep their addresses byte for byte.

## Consequence

- Every stored state cite has its own address, and a link to it opens exactly that part. The 24
  colliding jurisdictions no longer share a page.
- Old links keep working and settle on the new address with one permanent redirect. Their query
  (`view`, `session`, `mine`) survives.
- A new address costs one index probe on the unique key. An old address costs the same tail
  lookup it did before, plus at most one exact probe when its tail happens to start with a marker.
- Addresses are readable because they carry the cite (`NY-+N.Y._Tax_Law`,
  `CA-+Cal._Bus._~26_Prof._Code_~C2~A7_1`), and a character outside the safe set is visibly
  escaped rather than silently changed.
- `apps/web/test/k751-statute-addresses.test.ts` seeds New York and California cites that used to
  collide (plus a cite with every escaped character), and checks that every address is distinct,
  that each resolves to its own cite with one index probe, that `NY-Law` and `CA-1` still resolve
  and redirect with their query, and that the Washington and U.S. Code addresses did not move.
