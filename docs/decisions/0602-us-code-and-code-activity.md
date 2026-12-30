# 0602 Every code's levels, cross-references, activity, and the U.S. Code source

- Date: 2026-12-05
- Task: K-561. Builds on K-168 and decision 0599 (the RCW), decision 0071 (events belong to
  bills), decision 0369 (free sources are approved in advance), decision 0251 (grants in a
  migration in schema.sql's order), and decision 0340 (the transaction pooler).

## Context

K-168 gave Kestrel the RCW as title > chapter > section, its text by as-of date, and the bill
sections that change each cite. The owner wants every jurisdiction's statutes shown as a tree
map, a sunburst or icicle, a collapsible outline, and a web, coloured by the bills that change
each part. That needs deeper levels than the RCW uses, the cites one section names, and a cheap
count of the bills changing every node. This file records the model and the U.S. Code source; the
views come in a later task.

## Source survey: the United States Code (2026-12-05)

| Host | What it serves | robots.txt | Used |
| --- | --- | --- | --- |
| `uscode.house.gov/download.html` | The current release point, each title's own release point, and one USLM XML zip per title | `User-agent: Slurp / Disallow: /` only | Yes |
| `uscode.house.gov/download/releasepoints/...` | The same zips, by release point | none beyond the above | Yes |
| `uscode.house.gov/us/usc/t<N>/s<number>/` | The official section page | allowed | Linked, never read |
| `uscode.house.gov/priorreleasepoints.html` | Older release points | allowed | No: only the current one is read |

The Office of the Law Revision Counsel prepares and publishes the Code under 2 U.S.C. 285b. The
site has no terms page beyond its privacy policy, and the law itself is public domain. The only
robots.txt rule names Slurp, so the shared Fetcher's Kestrel User-Agent is allowed and the
default 1 request per second applies (rules 12 and 13). Decision 0369 approves the source in
advance: free, no key, and its terms, robots.txt, and the law allow our use.

## Decision

1. **Levels and depth** (Alembic `k561_code_levels`). `core.statute_nodes.level` is text with a
   CHECK over `title`, `subtitle`, `division`, `part`, `subpart`, `chapter`, `subchapter`,
   `article`, `subdivision`, and `section` (rule 27: never an enum). `depth` is the distance from
   the title, 0 for a title, so the same level can sit at different depths in different codes.
   Washington keeps its rows and gets depth 0/1/2. `section_count` on a non-section node is the
   number of sections beneath it, maintained after each walk, so the tree map sizes blocks
   without a heavy query (rule 25).
2. **Cross-references** (`core.statute_references`). One row per `(jurisdiction, from_cite,
   to_cite)` with `to_jurisdiction_id` and `kind` (`cites`, `see_also`). The store parses each
   section's newest stored body with its jurisdiction's own patterns: RCW `49.46.020` and
   `chapter 49.46 RCW`; U.S. Code `42 U.S.C. 1983` and `section 1983 of title 42`. A section
   does not reference itself. The target may name a statute not stored yet; the web view links
   only stored ones.
3. **Activity rollup** (`core.statute_activity`). For every session and every node, `bills` is
   the number of distinct bills whose sections change the node or a descendant, `sections` the
   number of distinct bill sections, and `last_action_on` the latest of those bills' actions.
   A bill that changes two sections of one node counts once in `bills`. The daily `statutes
   links` step rebuilds it after the links, in one transaction per jurisdiction, under the same
   lock and cron line; a rebuild with no change writes nothing. The web role reads it; the
   normalizer writes it (rule 2).
4. **U.S. Code loader `us-code`**. Read `download.html` every weekly run. For each title, compare
   the page's own release point with the title node's `source_stamp`; fetch the XML zip only when
   it changed (or `--force`). Every zip goes to R2 and `ingest.raw_objects` before parsing (rule
   3). USLM structural elements become nodes (`42 U.S.C. ch. 21`, `42 U.S.C. pt. A`, ...), and
   each section becomes `42 U.S.C. 1983`; its content is the body, its source credits are the
   history, and its notes are the notes. The official URL is
   `https://uscode.house.gov/us/usc/t<N>/s<number>/`. The same store functions as the RCW write
   the rows; nothing forks.
5. **Schedule.** Weekly on Sunday at 10:27 UTC, ten minutes after the RCW start, under the same
   `/tmp/kestrel-statutes.lock`, `slot.sh`, and catch-up lane. `job.sh us-code-start` starts the
   first read by hand. A freshness target of 8 days is seeded for `us-code` at the federal
   jurisdiction, not in-session only.
6. **Fixtures.** Title 1's real 42 KB zip and the real download page are committed under
   `services/ingest/tests/fixtures/k561_us_code/`; no test reads the live site (rule 14). The
   parser tests also use a small synthetic USLM document for the deeper levels Title 1 lacks.

## Consequences

- The first U.S. Code read is about 47 title zips (title 1 is 42 KB; the largest is several MB);
  later runs read the page and only titles whose release point moved.
- Washington's existing rows and tests keep their meaning: depth 0/1/2, no section count on a
  section, and the same tombstones after a complete walk.
- Cross-references and activity are empty for a jurisdiction until its first read/links run.
  The views must say when they have no data rather than show mock rows (rule 10).
- A later state adds its cite patterns to `store._REFERENCES` and its own loader; the tables and
  the daily rebuild already fit every jurisdiction.
