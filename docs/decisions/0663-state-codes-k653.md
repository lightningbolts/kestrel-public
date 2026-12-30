# 0663 State code adapters: Florida, North Dakota, Colorado, Michigan, and D.C.

- Date: 2026-12-08
- Task: K-653. Builds on K-651 and decision 0660 (the adapter interface and West Virginia), the
  source survey in decision 0661, and decisions 0369 (free sources), 0618 (linear cite lists), and
  0602 (code levels and cross-references).

## Context

Decision 0661 surveyed the 51 jurisdictions without a stored code and named the first bulk
sources. This task builds five adapters on K-651's `StateCode` interface: Florida, North Dakota,
Colorado, Michigan, and the District of Columbia. Each was rechecked on 2026-12-08 with the
Kestrel User-Agent at one request per second per host. The survey's page counts and, for three
states, its source shape changed once the host's own bulk directory was read.

## Sources actually used

| Jurisdiction | Source | Fetch units | Change marker | robots.txt and terms |
| --- | --- | --- | --- | --- |
| FL | `www.leg.state.fl.us/statutes/` chapter pages | main index + 49 title pages + one per chapter (≈1,050) | edition year from the index ("2026 Florida Statutes") | `*` disallows only `/employees/`; the privacy statement has no bar; public law |
| ND | `ndlegis.gov/api/data/century_code.json` | 1 (67 MB) | file `Last-Modified` | `*` allows the API path; `/core/` assets and search are disallowed; privacy policy read, no bar; public law |
| CO | `olls.info/crs/crs2026-htm.zip` | 1 (37 MB) | file `Last-Modified` | `*` disallows only `/crs-archive/`, so `/crs/` is allowed; public law |
| MI | `legislature.mi.gov/documents/mcl/` | directory listing + one XML per chapter (≈500) | the listing's file date and time | robots.txt is 404 (allow); Automated Data Collection Policy permits collection at ≤1 request/s; public law |
| DC | `code.dccouncil.gov/us/dc/council/code/index.json` | index + one JSON per chapter (≈400) | the index's ETag | `*` allows `/`, disallows `/_*`; Cloudflare content signal is `search=yes,ai-train=no`, and Kestrel stores the law, it does not train a model; public law |

No key is needed for any of the five. No source costs money, and decision 0369 pre-approves all
five.

## Deviations from decision 0661

1. **Florida is not a usable bulk zip.** `FLLawDL2026.zip` is a Folio Views CD distribution:
   the statute text is in proprietary `.nxt` files beside `setup.exe` and Java applets, not in
   HTML. Kestrel therefore reads the official chapter pages, which carry a chapter's heading and
   every section's text. That is about 1,000 requests instead of one, but it is the cheapest
   source that can be parsed without a proprietary reader. The published edition year is the
   stamp, so a same-year rerun reads only the index and the 49 title pages.
2. **Michigan has a bulk XML directory.** The survey expected chapter-range pages. The
   Legislature's own Automated Data Collection Policy points at `documents/mcl/`, which serves
   one UTF-16 XML file per chapter and a dated directory listing. That is both cheaper and more
   stable than the page walk, so the adapter uses it.
3. **D.C. is read per chapter, not per section.** Each chapter's `index.json` already carries
   every section and paragraph, so a full read is about 400 requests rather than one per section.
4. **Colorado is one request.** The archive is one file; the index page the survey counted is not
   needed.

## Decision

1. Each state is one module under `services/ingest/src/kestrel_ingest/statutes/states/`, one
   fixture directory under `services/ingest/tests/fixtures/k653_<abbr>/`, and tests in
   `tests/test_k653_state_codes.py`. The package registry needs no edit.
2. `plan()` returns the fewest units the source allows. Florida and Michigan read a small index
   or listing during planning; the other three HEAD their one file. Every unit carries the
   source's own change marker when it publishes one.
3. Only statute text is stored: Florida's History and Note blocks, Colorado's source and editor's
   notes, Michigan's history, and D.C.'s non-paragraph metadata are dropped. Headings, parents,
   sort keys, and official URLs are kept. North Dakota and Colorado are one-file units, so each
   writes one root title node (`N.D. Cent. Code`, `C.R.S.`) with every title beneath it. The
   loader's skip logic keeps a stored subtree only when the unit's group is one of its ancestors;
   a single root node is what lets a skipped one-file unit keep every title it covers.
4. `cites_in_text()` reads the forms each state's bill text uses and returns the canonical cite:
   `Fla. Stat. § 440.09`, `N.D. Cent. Code § 14-02.4-03`, `C.R.S. § 8-5-101`,
   `Mich. Comp. Laws § 37.2202`, and `D.C. Code § 2-1402.11`. Florida's and Colorado's multi-cite
   lists use atomic groups, so a long list is linear (decision 0618).
5. The tests replay recorded fixtures only (rule 14). The fixtures are trimmed real slices: one
   Florida chapter with three sections, a North Dakota title/chapter subset, a Colorado title zip
   with three sections, a Michigan chapter with three sections, and a D.C. chapter with its
   sections.

## Consequences

- Five more codes can be loaded in the overnight window: three from a single file, two from a
  few hundred chapter requests each. All five write through the same store, links, and reference
  passes as West Virginia.
- A Florida rerun within one edition costs the index and 49 title pages. A Michigan rerun reads
  the listing and only the chapter files whose date changed; North Dakota, Colorado, and D.C.
  skip on their file or index marker.
- The web registry entry for these five states is out of this task's file ownership; the site
  will list them after a separate registry task, as decision 0660 already noted for a growing
  code list.
- The ten `skip` states in decision 0661 remain without a code page and are not touched.
