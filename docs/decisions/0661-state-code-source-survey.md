# 0661 State code sources: the 51 jurisdictions without a stored code

- Date: 2026-12-08
- Task: K-650. Builds on K-168 and decision 0599 (the Washington RCW), decision 0369
  (free sources and keys are approved in advance), decision 0602 (code levels, cross-references,
  and the U.S. Code), decision 0613 (statute ingest speed), and AGENTS.md rules 1, 12 to 14, and 22.

## Context

K-168 built the Washington slice: `wa-rcw` reads the Code Reviser's files and stores the RCW in
`core.statute_nodes`, `core.statutes`, and `core.statute_bill_links`. Every other state's code is
still absent, so a bill section outside Washington has no law page to link to and the Current law
acceptance check only runs for Washington. Before building any state loader, Kestrel needs the same
survey decision 0599 made for Washington: the official free source of the current compiled code, its
robots.txt and terms, whether it offers a bulk file or only pages, how many requests a full read
costs, and how its cites are written.

This covers the 49 states without a stored code (every state except Washington), plus the District
of Columbia and Puerto Rico: 51 jurisdictions. Only statute text is in scope. Annotations, editorial
notes, and headnotes are never taken, because several states publish the compiled code through a
commercial publisher that claims copyright in the annotations.

## Method

On 2026-12-08 every host below was read from this machine with the Kestrel User-Agent
(`Kestrel/0.1 (+https://kestrel.joinclick.co/bot; bot@kestrel.joinclick.co)`), at most one request
per second per host. For each jurisdiction the survey fetched `robots.txt`, the official code
landing page, and the terms or disclaimer page the site links to, then read the page structure to
find the bulk file or the page pattern. A source is `go-bulk` when one archive or API page carries
the whole code, `go-pages` when a walk of chapter or section pages is needed, and `skip` when there
is no official free host, robots.txt disallows the read, the host refuses the request, or the free
link lands on a commercial service whose terms forbid automated reading and public reuse.

Decision 0369 pre-approves every free source whose terms, robots.txt, and the law allow our use, so
none of the `go` rows needs the owner. The `skip` rows are listed with their reasons; no owner
question is raised. The NY Senate API key (`NEW_YORK_API_KEY`) and the Virginia LIS key
(`VA_API_KEY`) already exist on the worker. The Virginia key is for the bill/history API, not the
code: `law.lis.virginia.gov` is keyless. Indiana's code API needs `INDIANA_API_KEY`, which also
exists on the worker. DC's `DC_API_KEY` is for the Open States DC API, not the code site.

## Survey

Rows are ordered by cost: the bulk sources first (fewest requests first), then the page sources by
ascending request count, then the skips. Section counts and request counts are approximate; the
"requests" figure is what a first full read needs at 1 request per second.

| Jurisdiction | Source (host and pattern) | Strategy | Est. requests | Cite format | Verdict | Reason |
| --- | --- | --- | --- | --- | --- | --- |
| FL | `leg.state.fl.us/statutes/FLLawDL2026.zip` | bulk zip (HTML) | ≈30k sections → 1 (251 MB) | `Fla. Stat. § 760.10`; `Fla\. Stat\. § ?\d+\.\d+` | go-bulk | robots: `*` allowed, only `/employees/` disallowed; privacy statement read, no bar; public law. |
| ND | `ndlegis.gov/api/data/century_code.json` | bulk JSON (section `text`/`html` included) | 29,116 sections → 1 (70 MB) | `N.D. Cent. Code § 14-02.4-03`; `N\.D\. Cent\. Code § ?\d+-\d+\.\d+-\d+` | go-bulk | robots: `*` allowed, `/core/` assets disallowed; privacy policy read, no bar; public law. |
| CO | `olls.info/crs/crs2026-htm.zip` (index at `leg.colorado.gov/.../2026-crs-titles-download`) | bulk zip (HTML) | ≈25k sections → 2 | `C.R.S. § 8-5-101`; `C\.R\.S\. § ?\d+-\d+-\d+` | go-bulk | `olls.info` robots disallows only `/crs-archive/`, so `/crs/` is allowed; privacy policy read, no bar; public law. |
| WV | `code.wvlegislature.gov/wp-json/wp/v2/pages` | bulk WordPress REST (8 pages, full content) | ≈15k sections → 8 | `W. Va. Code § 5-11-9`; `W\. Va\. Code § ?\d+-\d+-\d+` | go-bulk | code-host robots allows `*`, only `/wp-admin/` disallowed; no terms page; public law. |
| MI | `legislature.mi.gov/Home/GetObject?objectName=mcl-chapters-…` | per chapter-range page (≈100 ranges) | ≈20k sections → ≈100 | `Mich. Comp. Laws § 37.2202`; `Mich\. Comp\. Laws § ?\d+\.\d+` | go-pages | robots: 404 (allow); Automated Data Collection Policy permits collection at ≤1 request/s; public law. |
| DC | `code.dccouncil.gov/us/dc/council/code/index.json` then per-section JSON | index + per-section JSON | ≈600 sections → ≈600 | `D.C. Code § 2-1402.11`; `D\.C\. Code § ?\d+-\d+` | go-pages | robots allows `*`, only `/_*` disallowed; no terms page; public law. |
| OR | `oregonlegislature.gov/bills_laws/ors/` (per-chapter files) | per-chapter HTML/PDF | ≈800 chapters → ≈800 | `ORS 659A.030`; `ORS ?\d+[A-Z]?\.\d+` | go-pages | robots disallows `/_layouts/` etc.; ORS pages allowed; no terms page; public law. |
| AK | `akleg.gov/basis/statutes.asp` | per-section HTML | ≈2.5k sections → ≈2.5k | `Alaska Stat. § 18.80.220`; `Alaska Stat\. § ?\d+\.\d+\.\d+` | go-pages | robots allows `*` `/`, disallows AI bots only; no terms page; public law. |
| VT | `legislature.vermont.gov/statutes/` | per-section HTML | ≈10k sections → ≈10k | `Vt. Stat. Ann. tit. 21, § 495`; `Vt\. Stat\. Ann\. tit\. \d+, § ?\d+` | go-pages | robots: `Crawl-delay: 30`, bill endpoints disallowed; disclaimers read (copyright notice); public law. |
| WY | `wyoleg.gov/statutes/` | per-title HTML | ≈10k sections → ≈10k | `Wyo. Stat. § 27-9-105`; `Wyo\. Stat\. § ?\d+-\d+-\d+` | go-pages | robots: 404 (allow); no terms page; public law. |
| NH | `gc.nh.gov/rsa/html/` | per-title HTML | ≈12k sections → ≈12k | `N.H. Rev. Stat. Ann. § 354-A:7`; `N\.H\. Rev\. Stat\. Ann\. § ?\d+-[A-Z]:\d+` | go-pages | robots: `*` group only `Crawl-delay: 11`; no terms page; public law. |
| ME | `legislature.maine.gov/statutes/` | per-title HTML | ≈12k sections → ≈12k | `Me. Rev. Stat. tit. 5, § 4572`; `Me\. Rev\. Stat\. tit\. \d+, § ?\d+` | go-pages | robots disallows `/LawMakerWeb` and search; statutes allowed; no terms page; public law. |
| RI | `webserver.rilegislature.gov/Statutes/` | per-title HTML | ≈12k sections → ≈12k | `R.I. Gen. Laws § 28-5-7`; `R\.I\. Gen\. Laws § ?\d+-\d+-\d+` | go-pages | robots: 404 (allow); no terms page; public law. |
| AZ | `azleg.gov/arsDetail/` | per-title HTML | ≈15k sections → ≈15k (Crawl-delay 120) | `A.R.S. § 23-1501`; `A\.R\.S\. § ?\d+-\d+` | go-pages | robots: `Crawl-delay: 120` for `*`; no terms page; public law. Slow but allowed. |
| DE | `delcode.delaware.gov` | per-title HTML | ≈15k sections → ≈15k | `Del. Code Ann. tit. 19, § 711`; `Del\. Code Ann\. tit\. \d+, § ?\d+` | go-pages | robots: 404 (allow); no terms page; public law. |
| ID | `legislature.idaho.gov/statutesrules/idstat/` | per-title HTML | ≈15k sections → ≈15k | `Idaho Code § 67-5909`; `Idaho Code § ?\d+-\d+` | go-pages | robots allows `*` (disallows `/wp-admin/`); site disclaimer read, no bar; public law. |
| MT | `mca.legmt.gov/bills/mca/` | per-title HTML | ≈15k sections → ≈15k | `Mont. Code Ann. § 49-2-303`; `Mont\. Code Ann\. § ?\d+-\d+-\d+` | go-pages | robots: only GPTBot/meta `Crawl-delay: 10`; no terms page; public law. |
| NV | `leg.state.nv.us/NRS/` | per-chapter HTML | ≈15k sections → ≈15k | `Nev. Rev. Stat. § 613.330`; `Nev\. Rev\. Stat\. § ?\d+[A-Z]?\.\d+` | go-pages | robots disallows some reports/exhibits; NRS allowed; no terms page; public law. |
| NM | `nmonesource.com/nmos/nmsa/en/` | per-chapter HTML | ≈15k sections → ≈15k | `N.M. Stat. Ann. § 28-1-7`; `N\.M\. Stat\. Ann\. § ?\d+-\d+-\d+` | go-pages | robots disallows a few item pages only; no terms page; public law. |
| CT | `cga.ct.gov/current/pub/` | per-chapter HTML | ≈20k sections → ≈20k | `Conn. Gen. Stat. § 46a-60`; `Conn\. Gen\. Stat\. § ?\d+[a-z]?-\d+` | go-pages | robots disallows `/html/`, `/asp/`, images; statutes allowed; no terms page; public law. |
| MA | `malegislature.gov/Laws/GeneralLaws` | per-chapter HTML | ≈20k sections → ≈20k | `Mass. Gen. Laws ch. 151B, § 4`; `Mass\. Gen\. Laws ch\. \d+[A-Z]?, § ?\d+` | go-pages | robots: `Disallow:` empty (allow); terms read: image copyright only; public law. |
| NE | `nebraskalegislature.gov/laws/statutes.php` | per-chapter HTML | ≈20k sections → ≈20k (Crawl-delay 3) | `Neb. Rev. Stat. § 48-1104`; `Neb\. Rev\. Stat\. § ?\d+-\d+` | go-pages | robots: `Crawl-delay: 3`; disclaimer read (copyright notice); public law. |
| NJ | `njleg.state.nj.us/legislative-downloads?downloadType=Statutes` (LIS gateway) | per-title HTML | ≈20k sections → ≈20k | `N.J. Stat. Ann. § 10:5-12`; `N\.J\. Stat\. Ann\. § ?\d+:\d+-\d+` | go-pages | robots allows `*` `/`; disclaimer read, no bar; public law. Download page is JS-driven, so the LIS gateway is the reliable read. |
| SC | `scstatehouse.gov/code/statmast.php` | per-title HTML | ≈20k sections → ≈20k | `S.C. Code Ann. § 1-13-80`; `S\.C\. Code Ann\. § ?\d+-\d+-\d+` | go-pages | robots disallows images/query/votehistory; code allowed; disclaimer read, no bar; public law. |
| UT | `le.utah.gov/xcode/` | per-section HTML | ≈20k sections → ≈20k (Crawl-delay 10) | `Utah Code § 34A-5-106`; `Utah Code § ?\d+[A-Z]?-\d+-\d+` | go-pages | robots: `*` `Crawl-delay: 10`; disclaimer read: legislative text explicitly free of copyright; public law. |
| IA | `legis.iowa.gov/law/statutory` | per-chapter HTML | ≈25k sections → ≈25k | `Iowa Code § 216.6`; `Iowa Code § ?\d+[A-Z]?\.\d+` | go-pages | robots disallows `/chambers/`; disclaimer read: restriction is on AP images, not text; public law. |
| KY | `apps.legislature.ky.gov/law/statutes/` | per-chapter HTML | ≈25k sections → ≈25k | `KRS 344.040`; `KRS ?\d+\.\d+` | go-pages | robots: 404 (allow); disclaimer read (copyright notice); public law. |
| MD | `mgaleg.maryland.gov/mgawebsite/Laws/Statutes` | per-article HTML | ≈25k sections → ≈25k | `Md. Code Ann., Lab. & Empl. § 3-702`; `Md\. Code Ann\., [A-Z][A-Za-z. &]+, § ?\d+-\d+` | go-pages | robots: 404 (allow); privacy notice read, no bar; public law. |
| WI | `docs.legis.wisconsin.gov/statutes/` | per-chapter HTML | ≈25k sections → ≈25k | `Wis. Stat. § 111.321`; `Wis\. Stat\. § ?\d+\.\d+` | go-pages | robots disallows frame/scroll/feed/search; statutes allowed; no terms page; public law. |
| IL | `ilga.gov/Legislation/ILCS/Acts?ChapterID=…` | per-act HTML | ≈30k sections → ≈30k (Crawl-delay 10) | `775 ILCS 5/2-101`; `\d+ ILCS \d+/\d+(-\d+)?` | go-pages | robots: `*` `Crawl-delay: 10`, `/api` and `/search` disallowed; ILCS allowed; Disclaimers read, no bar; public law. |
| IN | `api.iga.in.gov` (JSON API) | per-section JSON | ≈30k sections → ≈30k | `Ind. Code § 22-9-1-2`; `Ind\. Code § ?\d+-\d+-\d+` | go-pages | API requires `x-api-key` (`INDIANA_API_KEY` exists on the worker); public site is an SPA; no terms page; public law. |
| MN | `revisor.mn.gov/statutes/` | per-section HTML | ≈30k sections → ≈30k | `Minn. Stat. § 363A.08`; `Minn\. Stat\. § ?\d+[A-Z]?\.\d+` | go-pages | robots disallows `/alpha/`, `/beta/`, search; statutes allowed; no terms page; public law. |
| NC | `ncleg.gov/Laws/GeneralStatutes` | per-chapter HTML | ≈30k sections → ≈30k (Crawl-delay 2) | `N.C. Gen. Stat. § 143-422.2`; `N\.C\. Gen\. Stat\. § ?\d+-\d+` | go-pages | robots: `Crawl-delay: 2`; disclaimer read (photo copyright only); public law. |
| PA | `palegis.us/statutes` | per-title HTML | ≈30k sections → ≈30k | `43 Pa. Stat. § 955`; `\d+ Pa\. Stat\. § ?\d+` | go-pages | robots disallows `/cfdocs/` and `/legislation/bills/*`; statutes allowed; legal page read (DMCA); public law. |
| VA | `law.lis.virginia.gov/` | per-section HTML | ≈30k sections → ≈30k (Crawl-delay 10) | `Va. Code § 2.2-3900`; `Va\. Code § ?\d+(\.\d+)?-\d+` | go-pages | robots: `Crawl-delay: 10`, GPTBot disallowed; privacy page read, no bar; keyless code site (the LIS key is for bills). |
| LA | `legis.la.gov/legis/Laws_Toc.aspx` | per-title/chapter HTML | ≈35k sections → ≈35k | `La. R.S. 23:332`; `La\. R\.S\. \d+:\d+` | go-pages | robots: 404 (allow); no terms page; public law. |
| AL | `alaleg.gov/code-of-alabama` (GraphQL `alaleg.gov/graphql`) | per-section SPA/GraphQL | ≈40k sections → ≈40k | `Ala. Code § 25-5-1`; `Ala\. Code § ?\d+-\d+-\d+` | go-pages | robots: soft-404 HTML (allow); no terms page; public law. |
| MO | `revisor.mo.gov/main/` | per-chapter HTML | ≈40k sections → ≈40k | `Mo. Rev. Stat. § 213.055`; `Mo\. Rev\. Stat\. § ?\d+\.\d+` | go-pages | robots: 404 (allow); no terms page; public law. |
| SD | `sdlegislature.gov/Statutes` (sitemap `Statutes.xml`) | per-section HTML | ≈50k sections → ≈50k | `S.D. Codified Laws § 20-13-10`; `S\.D\. Codified Laws § ?\d+-\d+-\d+` | go-pages | robots allows `*`; sitemap lists the sections; no terms page; public law. |
| NY | `legislation.nysenate.gov/api/3/laws` | per-section JSON API | ≈60k sections → ≈60k | `N.Y. Lab. Law § 201-d`; `N\.Y\. [A-Z][a-z]+\. Law § ?[\d.-]+` | go-pages | API robots: `User-agent: *` no Disallow; `NEW_YORK_API_KEY` on the worker; public law. The public `nysenate.gov` site is Cloudflare-blocked, so use the API host. |
| TX | `statutes.capitol.texas.gov` (Angular SPA + JSON API) | per-section JSON | ≈100k sections → ≈100k | `Tex. Lab. Code § 21.051`; `Tex\. [A-Z][a-z]+\.? Code § ?\d+\.\d+` | go-pages | robots: soft-404 returns the homepage (allow); no terms page; public law. The API base is set at runtime, so the loader must capture it from the app config. |
| AR | `lexisnexis.com/hottopics/arcode` → `advance.lexis.com` | — | — | `Ark. Code Ann. § 16-123-107`; `Ark\. Code Ann\. § ?\d+-\d+-\d+` | skip | No official free host: the state links to LexisNexis. LexisNexis Terms §2.1 forbids robots/spiders and public or commercial reuse; robots.txt 404. |
| CA | `leginfo.legislature.ca.gov/faces/codes.xhtml` | — | — | `Cal. Lab. Code § 1102.5`; `Cal\. [A-Z][A-Za-z. ]+ Code § ?[\d.]+` | skip | Cloudflare managed challenge returns 403 to the Kestrel UA (and to a browser UA), so robots.txt and the code cannot be read from this machine. |
| GA | `lexisnexis.com/hottopics/gacode` → `advance.lexis.com` | — | — | `O.C.G.A. § 34-1-2`; `O\.C\.G\.A\. § ?\d+-\d+-\d+` | skip | No official free host: the state links to LexisNexis. LexisNexis Terms §2.1 forbids robots/spiders and public or commercial reuse. |
| HI | `capitol.hawaii.gov/hrscurrent/` | — | — | `Haw. Rev. Stat. § 378-2`; `Haw\. Rev\. Stat\. § ?\d+-\d+` | skip | Cloudflare returns 403 "Attention Required!" to the Kestrel UA; robots.txt and the code cannot be read. |
| KS | `ksrevisor.gov/statutes/` | — | — | `Kan. Stat. Ann. § 44-1004`; `Kan\. Stat\. Ann\. § ?\d+-\d+` | skip | robots allows, but `/statutes/` returns 403 Forbidden to the Kestrel UA and to a browser UA; the host refuses automated reads. |
| MS | `lexisnexis.com/hottopics/mscode` → `advance.lexis.com` | — | — | `Miss. Code Ann. § 25-9-149`; `Miss\. Code Ann\. § ?\d+-\d+-\d+` | skip | No official free host: the state links to LexisNexis. LexisNexis Terms §2.1 forbids robots/spiders and public or commercial reuse. |
| OH | `codes.ohio.gov` | — | — | `Ohio Rev. Code § 4112.02`; `Ohio Rev\. Code § ?\d+\.\d+` | skip | robots.txt: `User-agent: *` / `Disallow: /`; the official code host disallows every automated reader. |
| OK | `oscn.net` | — | — | `Okla. Stat. tit. 25, § 1302`; `Okla\. Stat\. tit\. \d+, § ?\d+` | skip | robots.txt: `User-agent: *` / `Disallow: /` (only `/rss/` allowed); the official free code host disallows the read. |
| PR | `estado.pr.gov/leyes-de-puerto-rico` → LexisNexis | — | — | `P.R. Laws Ann. tit. 29, § 155`; `P\.R\. Laws Ann\. tit\. \d+, § ?\d+` | skip | The free laws page links to LexisNexis (`lawsofpuertoricospan`), whose Terms §2.1 forbid robots and public reuse; no official free code host. |
| TN | `lexisnexis.com/hottopics/tncode` → `advance.lexis.com` | — | — | `Tenn. Code Ann. § 4-21-401`; `Tenn\. Code Ann\. § ?\d+-\d+-\d+` | skip | No official free host: the state links to LexisNexis. LexisNexis Terms §2.1 forbids robots/spiders and public or commercial reuse. |

## Decision

1. **Take the `go-bulk` sources first**, in this order: Florida, North Dakota, Colorado, West
   Virginia. Each writes the whole code from one or a few files through `Loader` (R2 and
   `ingest.raw_objects` first, rule 3), then parses it into `core.statute_nodes` and
   `core.statutes` with the same store functions as the RCW and U.S. Code (decision 0602). Only the
   statute text, captions, history, and notes the state publishes are stored; annotations are
   dropped.
2. **Then the `go-pages` sources**, in the order of the table. Each gets its own loader and its own
   later task. The loader walks the chapter or section pages, stores every raw page first, and
   writes one `core.statutes` row per section per as-of date (rule 4). The per-section cite regex in
   the table goes into `store._REFERENCES` so cross-references work for that jurisdiction.
3. **The `skip` states stay out.** Arkansas, Georgia, Mississippi, Tennessee, and Puerto Rico are
   LexisNexis-hosted and their terms forbid automated reading and public reuse. California and
   Hawaii answer with a Cloudflare challenge, Kansas refuses with 403, and Ohio and Oklahoma
   disallow every reader in robots.txt. Kestrel keeps its stored history and shows no code page for
   them (rule 10: a page with no data says so). A later change may retry California and Hawaii from
   the worker server, whose address may not be challenged; that needs its own decision and its own
   robots.txt read.
4. **Keys.** New York uses `NEW_YORK_API_KEY` on `legislation.nysenate.gov`; Indiana uses
   `INDIANA_API_KEY` on `api.iga.in.gov`; both keys already exist on the worker. A missing or
   refused key skips that source, not the run (decision 0369). Virginia's code site is keyless; its
   `VA_API_KEY` stays for the bill/history API.
5. **Rate and User-Agent.** Every loader uses the shared `PoliteClient`, the Kestrel User-Agent, and
   the host's `Crawl-delay` when it sets one (Arizona 120 s, Vermont 30 s, New Hampshire 11 s, and
   the rest as listed), else 1 request per second (rules 12 and 13). A host that later adds a
   `Disallow` or a `Crawl-delay` wins automatically through the shared robots parser.
6. **Fixtures.** Each loader records real fixtures from its source once and tests the parser on
   them; no test calls a live host (rule 14). The GPL boundary stays: no Kestrel package imports
   Open States code (rule 22); a loader reads its own source directly.

## Consequences

- The first full reads are cheap for Florida, North Dakota, Colorado, and West Virginia (one to
  eight files). The page sources cost between about 100 requests (Michigan) and about 100,000
  (Texas) per full read, and Arizona and Vermont are slow because of their `Crawl-delay`.
- The bulk sources can be loaded first and give Kestrel four large codes quickly; the page sources
  follow one task at a time, each with its own fixtures, loader, and acceptance check.
- The ten skip states have no code page and their bill sections show no statute link until a source
  becomes readable. Nothing is mocked (rule 10).
- This file is a survey, not a build. Each `go` row needs its own task and its own recorded
  fixtures before it ships.
