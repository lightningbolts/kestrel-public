# 0524 The bill page's "Who signed in" panel

- Date: 2026-12-04
- Task: K-471

## Context

The owner asked that bill pages show testimony from the sources Kestrel reads. Decision 0522 loads Texas witness lists into `core.testimony` (organizations) and `core.testimony_counts` (individuals as counts), and decision 0521 lists, for every jurisdiction, whether a testimony source is built, queued, blocked, or not published. Design spec section 11 describes "Who signed in": a table of organizations by position (Support, Oppose, Other) and mode, then one line of counts for individuals, never a person's name. The coordinator suggested the labels For, Against and On; the design spec ranks above that suggestion (AGENTS.md section 2), so the panel uses Support, Oppose and Other.

## Decision

1. **Placement.** The public bill page shows the panel in its main column, after the fiscal note, with a `.section-head` heading and its source line. The embed page has no fiscal note panel and gets no testimony panel.
2. **Content.** One box per non-removed hearing with an item for the bill that has an organization or a nonzero individual count, newest first. The box heads with the committee and the hearing's day in the legislature's zone, or the chamber when the hearing names no committee. The table lists organizations (merged orgs under the org they were merged into) by position Support, Oppose, Other, then most people, then name. Position words are navy (support) and amber (oppose), using the existing `.pos-support` and `.pos-oppose` classes; Other stays in plain ink. Words carry the meaning, not color alone.
3. **Individuals only as counts.** The loader reads only `core.orgs` names and numbers; its types have no field for a person's name (rule 11, decision 0522). One line per hearing counts individuals by position in the order support, oppose, other, leaving out a position with none, with no closing period, as in the spec's example.
4. **Copy.** Neon (Gemini via agy) wrote the hearing line, table headers, participation values (Spoke, Signed in only, Written testimony), the individuals fragments, the empty lines (Florida's included) and the muted note. Kestrel applies them word for word. Neon's fragments repeat "people" in each part ("41 people supported it, 12 people opposed it"); the spec's example omits the second "people", and the copy is used as written.
5. **Empty lines by jurisdiction,** from decision 0521's testimony column:
   - A legislature whose adapter Kestrel runs (`TESTIMONY_READ`: Texas, `tx-witness`) with a succeeded run: no one has signed in at any hearing Kestrel has read. Before its first succeeded run, and for every legislature whose source is queued: Kestrel has not loaded testimony records yet.
   - No public source (Alabama, Arkansas, Georgia, Indiana, Massachusetts, Mississippi, Montana, New York, North Carolina, South Carolina, West Virginia, Puerto Rico, New Jersey, Louisiana, New Mexico, Wyoming): the state does not publish who testified on bills.
   - Blocked by the site (Arizona, Tennessee, Oklahoma, D.C.): the legislative website restricts automated access. `lib/blockedSites.ts` gains a `testimony` flag: Oklahoma and Tennessee, and new entries for Arizona (`apps.azleg.gov` robots.txt) and D.C. (LIMS robots.txt) with no text hosts.
   - Florida, blocked in 0521 because its appearance records are scanned handwriting with home addresses, not because of robots.txt, has its own Neon line: it publishes testimony records only as scanned handwritten forms with home addresses and emails, so Kestrel does not read them.
   - Washington: Kestrel has asked for the sign-in records (decision 0113).
6. **Cost and source.** Three indexed reads by bill (`hearing_items_bill`, `testimony_bill`, the counts' primary key), cached with the bill's tag like the fiscal panel (rule 25). The source line cites the adapter's newest succeeded run. `kestrel_web` already has select on all of `core`; no migration.

## Consequence

- Texas bills show their witness lists once `tx-witness` runs; other legislatures show the empty line that fits their source until their own testimony task (0521 point 6) lands and adds them to `TESTIMONY_READ`.
