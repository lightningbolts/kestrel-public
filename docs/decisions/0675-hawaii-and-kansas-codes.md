# 0675 State code adapters: Hawaii and Kansas

- Date: 2026-12-08
- Task: K-669. Builds on K-651 and decision 0660 (the adapter interface and West Virginia), K-650
  and decision 0661 (the source survey), decision 0369 (free sources are approved in advance),
  decision 0618 (linear cite regexes), and decision 0662 (the web reads `core.statute_codes`).

## Context

Decision 0661 skipped Hawaii and Kansas: `data.capitol.hawaii.gov` answered its Cloudflare
challenge with 403, and `ksrevisor.gov/statutes/` answered 403 to the Kestrel User-Agent and to a
browser. From this machine on 2026-12-08 both hosts answer 200 with the same User-Agent, so the
same survey was repeated here.

| Host | What it serves | robots.txt | Terms | Used |
| --- | --- | --- | --- | --- |
| `data.capitol.hawaii.gov/hrscurrent/` | The current HRS as an IIS directory listing: one folder per volume, one per chapter (`HRS0431`), one HTML page per section, and one chapter page per folder with the chapter heading, its articles, and every section heading | `User-agent: *` allows every path but the ASP.NET `*.axd` handlers (`Disallow: /*.axd`, `Disallow: /WebResource.axd`) | The Legislature's privacy statement (`/privacy.aspx`) covers personal information, cookies, and testimony; it raises no bar on reading the site, and the HRS is public law | Yes, for both the plan and the text |
| `www.ksrevisor.gov/ksa.html` | The 91 chapters, each `statutes/ksa_ch<N>.html` tree page with its articles, section numbers, captions, and section addresses | `User-agent: *` disallows only `/images/`, `/cgi-bin/`, `/err/`, `/css/`, `/sjtest/`, and `/scripts/` | No terms page; the FAQ and open-records page read, no bar; the KSA is public law | Yes, for the plan and the tree |
| `www.ksrevisor.gov/statutes/chapters/ch<N>/<NNN>_<NNN>_<NNNN>.html` | One section's text, its history, and the Revisor's annotations | allowed as above | as above | Yes, for the text |

Both hosts were read with the Kestrel User-Agent at one request a second. The Revisor's server
publishes no `Last-Modified` and the section pages carry no date of their own. Its bill PDFs
(`kslegislature.gov/.../documents/…pdf`) are behind a Cloudflare challenge from this machine, so
the four real Kansas bill sentences in the test come from the enacted session laws the Secretary
of State publishes as HTML (`sos.ks.gov/publications/sessionlaws/2026/Chapter-103-HB-2192.html`
and `Chapter-114-HB-2479.html`), which print the same bill text. The Hawaii bill sentences come
from the Legislature's own bill files (`capitol.hawaii.gov/sessions/session2026/bills/`).

Hawaii's section count is about 20,000, so a full read is one root listing, 14 volume listings,
about 600 chapter listings and chapter pages, and one page per section. Kansas costs one index,
91 tree pages, and one page per section, and a reopened run costs the same because there is no
change marker to skip on; the content hash still keeps an unchanged section from writing a row
(rule 4).

## Decision

1. **One module per state** (`statutes/states/hi.py`, `statutes/states/ks.py`), implementing the
   K-651 interface. The registry finds both by abbreviation, and both load through the shared
   `PoliteClient`, the R2/`ingest.raw_objects` path, the parallel loader, and the one writer
   queue. Nothing shared changed.
2. **Plan as few requests as the layout allows.**
   - Hawaii: the root listing, each volume listing, and each chapter folder's listing, then that
     chapter's page and its section pages. A chapter's folder listing carries every section file
     with its date, so the plan is two listings deep, never a guessed file name.
   - Kansas: the index, then each chapter's tree page, then one page per section it names. A
     "21-5213 through 21-5219" entry is a repealed range with one page and no section text, so it
     gets no node and no fetch.
3. **The change stamp is the source's own marker, where it has one.** Hawaii's chapter folder
   listing prints each file's date; the newest date among the files Kestrel reads is the chapter's
   stamp, and every unit of the chapter carries it, so an unchanged chapter costs its folder
   listing only on the next run. Kansas publishes no date (no `Last-Modified`, no page date), so
   its units carry no stamp and every run re-reads the chapter pages and sections.
4. **Canonical cites.** Hawaii keeps the colon in the chapter part: a section is
   `Haw. Rev. Stat. § 431:10C-301`, its chapter is `Haw. Rev. Stat. ch. 431:10C`, and an ordinary
   chapter is `Haw. Rev. Stat. ch. 46`. The chapter is the root of its tree and the article-headed
   parts of the large insurance chapters hang beneath it, because the HRS prints a division, title,
   or subtitle heading only on the page where that part begins (chapter 432's page names no title)
   and a chapter page therefore cannot be trusted to place itself in a title. Kansas stores
   `Kan. Stat. Ann. § 21-5402`, `Kan. Stat. Ann. ch. 21`, and `Kan. Stat. Ann. art. 54`. Both
   `path_slug` and the grouped stamp use the chapter cite.
5. **Cites in bill text.**
   - Hawaii bills write "Section 141-3, Hawaii Revised Statutes, is amended" and "Chapter 431:10C,
     Hawaii Revised Statutes, is amended", so a cite counts only when it names the code in the
     same clause. A bare "section 152-4" inside amended text is a cross-reference, not the subject
     of the bill, and matching it would link every inserted reference as an amendment. The code's
     own text does write its cross-references bare, so `reference_cites` reads those as well.
   - Kansas bills write "K.S.A. 21-5402 is hereby amended", "K.S.A. 2025 Supp. 21-5402", "K.S.A.
     21-5402 and 21-5403", "K.S.A. 21-5426(b)", and numbers with a thousands comma ("K.S.A.
     66-1,143"), so the reader takes the list after the prefix, drops a subsection, and keeps the
     comma. A KSA number's comma is a thousands separator, so ", " always starts the next number.
     Neither reader matches another state's code name, a bill's own "SECTION 2.", or the Kansas
     Administrative Regulations ("4-68-3 … Hawaii Administrative Rules").
   - Both cite readers are linear: the list forms use an atomic group and the Kansas list steps
     are anchored at the end of the previous number (decision 0618).
6. **Fixtures.** `services/ingest/tests/fixtures/k669_hi/` and `k669_ks/`. The root, volume, and
   chapter listings and the chapter index are slices of the recorded pages holding two or three
   chapters, as decision 0660 allowed for the West Virginia sitemap; the chapter pages and section
   pages are recorded whole. No test calls a live host (rule 14), and every file is well under
   1 MB.
7. **No web change.** Decision 0662 has the web read `core.statute_codes` and the references
   table, so Hawaii and Kansas appear at `/law/hi` and `/law/ks` once a load finishes. A state
   with no row is still a 404 that says so (rule 10).

## Consequences

- Hawaii and Kansas leave the skip list of decision 0661, and their bill sections now link the
  statutes they change. The other skip states stay out.
- A same-day re-run of Hawaii reads only the root, volume, and chapter listings and skips every
  unchanged chapter; a changed chapter is read again, and its unchanged sections still write no
  row. Kansas re-reads its chapter pages and section pages each run because its server gives
  nothing to compare, at one request per section.
- Hawaii's chapter 431 is a tree of five levels at most (chapter, article-chapter, section), and
  a bill citing "Chapter 431:10C, Hawaii Revised Statutes" links a stored chapter rather than a
  dangling cite.
- The two adapters must be fetched from an address both sites accept. If a host later refuses the
  worker's address the way it refused the survey's, the run skips that state and keeps its stored
  history (decision 0369) rather than failing the others.
