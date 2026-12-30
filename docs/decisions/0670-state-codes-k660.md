# 0670 State codes K-660: Alabama, Missouri, South Dakota, New York, Texas

- Date: 2026-12-08
- Task: K-660. Builds on K-651 and decision 0660 (the state code adapter), decision 0661 (the
  source survey), decision 0369 (free sources and keys are approved in advance), decision 0618
  (linear-time cite regexes), and AGENTS.md rules 1, 12 to 14.

## Context

K-651 added one adapter per jurisdiction under `statutes/states/`. This task adds the five states
it named: Alabama, Missouri, South Dakota, New York, and Texas. Each source was rechecked from
this machine on 2026-12-08 with the Kestrel User-Agent at no more than one request a second. The
rule is to prefer a whole-code, whole-title, or whole-chapter file over per-section pages.

## Sources used

| State | Source | Strategy | Requests for a full read | Cite |
| --- | --- | --- | --- | --- |
| MO | `revisor.mo.gov/main/Home.aspx` then `/main/ViewChapter.aspx?chapter=<n>` | the home page lists every title and chapter; one page carries a whole chapter's text | about 470 | `Mo. Rev. Stat. § 213.010` |
| SD | `sdlegislature.gov/api/Statutes/<title>.html?all=true` | the site's own API returns a whole title (UTF-16) in one answer; `/api/Statutes/Title` lists the 71 titles; `/api/Statutes/LastStatuesEffectiveDate` is the stamp | 71 | `S.D. Codified Laws § 20-13-10` |
| TX | `statutes.capitol.texas.gov/assets/StatuteCodeDownloads.json` then `tcss.legis.texas.gov/resources/Zips/<CODE>.htm.zip` | one zipped HTML chapter set per code, stamped by the zip's `Last-Modified` | 29 | `Tex. Lab. Code § 21.051` |

### Robots.txt and terms

- **Missouri.** `revisor.mo.gov/robots.txt` redirects to `/main/Home.aspx`; the answer is the home
  page, which says `index, follow` and names no `Disallow`. The Help and Info pages were read;
  they set no restriction on reading or reusing the statute text. The RSMo is public law.
- **South Dakota.** `sdlegislature.gov/robots.txt` allows `*` except image assets and the PDF
  viewer, and names the statute sitemaps. The Disclaimer page (read from the site's app bundle,
  because the route is client-rendered) makes no reuse restriction; it says the printed code
  prevails on an inconsistency. The code is public law.
- **Texas.** `statutes.capitol.texas.gov/robots.txt` answers with the app's home page (a soft
  404), so the read is allowed; `tcss.legis.texas.gov/robots.txt` answers 404, which allows the
  read. No terms page was found and the statutes are public law. Only the statute text is kept;
  the `Acts ...`, `Added by`, and `Amended by` history lines are dropped.

## States not built

- **Alabama.** The only source is the Angular/Next app's GraphQL endpoint at
  `alaleg.gov/graphql`. It answers `403 Forbidden` with an empty body to the Kestrel User-Agent
  (and to a browser User-Agent), and the page HTML that is served contains no section text. There
  is no bulk file. Building it would mean bypassing the host's refusal, which rules 12 and 13 do
  not allow, and rule 14 forbids fixtures made up without a real answer. The source survey's
  verdict (`go-pages`) assumed the endpoint was readable; that is the deviation from 0661.
- **New York.** `legislation.nysenate.gov/api/3/laws` answers `401` with "A valid API key is
  needed". `NEW_YORK_API_KEY` is not on this machine, and `www.nysenate.gov/legislation/laws` is
  a Cloudflare challenge (`403`, "Just a moment..."). Decision 0369 skips a source whose key is
  missing instead of failing a run; no real fixture can be recorded without the key. The adapter
  waits for the key on the worker.

## Decision

1. **Build the three readable states now**: Missouri, South Dakota, and Texas. Each is one module
   in `statutes/states/`, one fixture directory, and the shared K-660 test. Alabama and New York
   stay out until a readable official source (or the New York key) is available, as above.
2. **South Dakota reads whole titles, not sections.** The survey counted per-section pages; the
   API's `?all=true` answer is one title in one request, so a full read costs 71 requests. The
   global `LastStatuesEffectiveDate` is the unit stamp: a title whose stored stamp still matches is
   not read again.
3. **Texas reads whole-code zips, not per-section JSON.** The download page names each code's
   `/Zips/<CODE>.htm.zip` on `tcss.legis.texas.gov`; the survey watched the Angular host and
   missed the file server. A zip is fetched, stored to R2, and parsed into its code, chapters, and
   sections. The zip's `Last-Modified` header is the stamp. The `StatuteCodeDownloads.json` list
   also names the Constitution, Vernon's Civil Statutes, and the uncodified insurance acts; those
   are not codes and are skipped.
4. **Missouri reads the home page and each chapter, with no stamp.** The host sends neither
   `Last-Modified` nor `ETag` and the pages name no revision date, so there is no source marker to
   compare; every chapter is read again (rule 4 still keeps an unchanged section from writing a
   row). The home page is its own unit so its title and chapter nodes are written from a stored
   raw payload (rule 3).
5. **The interface has no header read in `plan`.** Texas needs the zip's `Last-Modified` before
   the fetch. The module reads `client.client.head` when the loader gives it a live client, and
   falls back to no stamp (so the code is read again) when it does not. This stays inside the
   module; no shared file changes.
6. **Cites.** Missouri canonically stores `Mo. Rev. Stat. § 213.010` and finds "section 213.010,
   RSMo", "RSMo § 213.010", and "Mo. Rev. Stat. § 213.010". South Dakota stores `S.D. Codified
   Laws § 20-13-10` and finds `SDCL 20-13-10`, `S.D. Codified Laws § 20-13-10`, and "section
   20-13-10 of the South Dakota Codified Laws". Texas keeps the code name and stores `Tex. Lab.
   Code § 21.051`; it finds "Section 21.051, Labor Code", "Section 71.02(a), Penal Code",
   "Chapter 522, Business & Commerce Code", and `Tex. Lab. Code § 21.051`. All regexes are linear
   (decision 0618), and another state's cite is not matched.

## Consequences

- A first read costs about 29 requests for Texas, 71 for South Dakota, and 470 for Missouri, at
  one request a second per host.
- Re-runs skip every Texas code and every South Dakota title whose stamp is unchanged. Missouri
  is read again, because its host publishes no change marker.
- Alabama and New York have no code page until their sources open up; the site says so rather
  than showing mock data (rule 10).
- Fixtures are the real files, trimmed to a few chapters or sections:
  `services/ingest/tests/fixtures/k660_mo/`, `k660_sd/`, and `k660_tx/`. No test calls a host.
