# 0301 Fiscal notes for every legislature: the survey and the tiers

- Date: 2026-11-28
- Task: K-221

## Context

Washington is the only legislature with fiscal impact on bill pages: production holds 19,724 OFM fiscal notes (decisions 0112, 0138, 0248) and nothing for any other jurisdiction. `core.bill_documents` is empty, and no Open States document carries a fiscal note. The owner asked whether every jurisdiction can have fiscal impact per bill like Washington. Rule 1 allows only free, keyless sources.

On 2026-11-28 we checked all 50 states, Puerto Rico, the District of Columbia and Congress. For each we fetched the publisher's pages, one real 2025 or 2026 note where we could, and the host's `robots.txt`. Hosts that refused our connection (West Virginia, New Mexico) or put a bot wall in front of their notes (cbo.gov, Minnesota's PDFs, leginfo) are marked as such. Nothing was routed around a block.

## Decision

### The tiers

- **A, amounts in a table we can read.** Each note prints its amounts in a fixed table by fiscal year and fund, in HTML (or text from a structured feed), so the cells can be read without guessing at layout. We store the link and parse the amounts into `core.fiscal_notes`, and the fiscal panel and roll-up work as they do for Washington.
- **A-PDF, a fixed table inside a text PDF.** The same kind of table, but in a PDF. Each needs a position-based parser like OFM's (decision 0112) and a check that its rows add up before its amounts are trusted. Until a state's parser lands, it is tier B: the link and the text, no amounts. Each state's parser is its own task.
- **B, a document we can link to and read.** Notes in prose, or tables that change from note to note. We store the link; amounts are not parsed. The text can feed summaries later.
- **Link only.** The note exists and the bill data we already read names it, but the host's `robots.txt` or a bot wall forbids fetching the note itself (rule 12). We store the link and never fetch it.
- **C, nothing to carry.** The legislature publishes no per-bill fiscal notes, or its site forbids automated reading entirely, or nothing could be confirmed.

### The survey

"Seen" says whether an adapter Kestrel already runs reads the link today.

| Jurisdiction | Publisher | Where the notes are | Format | Amounts | Seen | Tier |
| --- | --- | --- | --- | --- | --- | --- |
| Alabama | LSA Fiscal Division | `alison.legislature.state.al.us/files/pdf/SearchableInstruments/<session>/FiscalNotes/FN-<id>-<n>.pdf`, listed on the bill page | Text PDF | Prose | No | B |
| Alaska | Executive agencies, posted by Legislative Affairs | `akleg.gov/PDF/<leg>/F/<bill>-<n>-<seq>-<date>-<agency>-<Y/N>.PDF`, the bill page's Fiscal Notes tab | Text PDF, OMB form | Fixed: FY columns, fund-source rows, in thousands | No | A-PDF |
| Arizona | JLBC | `azleg.gov/legtext/<leg>/<session>/fiscal/<bill>.DOCX.pdf`; index at azjlbc.gov | Text PDF | Prose; on request only (about 112 a year); Crawl-delay 120 | No | B |
| Arkansas | DFA and others, tax, retirement and mandate bills only | `arkleg.state.ar.us/Home/FTPDocument?path=/Assembly/<yr>/<session>/Fiscal Impacts/<bill>-DFA1.pdf` | Text PDF | Prose lines by FY | No | B |
| California | No fiscal notes. Committee analyses carry a fiscal summary | leginfo bill analysis tab (behind a Cloudflare challenge); `BILL_ANALYSIS_TBL` in the pubinfo bulk zip | Analysis documents | Prose | Pubinfo zip, table not read | B |
| Colorado | Legislative Council Staff | `leg.colorado.gov/bill_files/<id>/download`, the bill page's Fiscal tab | Text PDF | Fixed tables by fund | No | Link only: `robots.txt` disallows `/bill_files/*/download` |
| Connecticut | Office of Fiscal Analysis | `cga.ct.gov/<yr>/FN/PDF/<yr><bill>-R<nn>-FN.PDF`; FTP listing `ftp.cga.ct.gov/<yr>/fn/pdf/` | Text PDF | Fixed: agency, fund-effect, two FYs | No | A-PDF |
| Delaware | Controller General | `legis.delaware.gov/json/BillDetail/GetPdfDocument?fileAttachmentId=<id>`, bill page "Fiscal Note/Fee Impact" | Text PDF | FY lines, no fund split; impact bills only | No | B |
| District of Columbia | OCFO | `app.cfo.dc.gov/services/fiscal_impact/` search | Text PDF memo | Prose | Kestrel does not run D.C. (decision 0262); LIMS disallows all | C |
| Florida | Senate and House committee staff | Analyses tab on `flsenate.gov/Session/Bill/<yr>/<n>` | Text PDF | Prose "Fiscal Impact Statement" | No | B |
| Georgia | Audits and Accounts with OPB, on request (about 75 a biennium) | `opb.georgia.gov/budget-information/fiscal-notes/...`, `legis.ga.gov/api/legislation/document/...` | Text PDF letter | Some tables, no fixed layout | No | B (an executive host; needs the owner's approval) |
| Hawaii | None | No fiscal note program (LRB Report No. 1, 2026) | | | | C |
| Idaho | The sponsor ("Statement of Purpose / Fiscal Note") | `legislature.idaho.gov/wp-content/uploads/sessioninfo/<yr>/legislation/<bill>SOP.pdf` | Text PDF | Prose, sponsor-written | No | B |
| Illinois | Agencies, on a member's request | Prose inside the BillStatus XML on the ILGA FTP | XML, prose | Prose; rare | The XML, not read | B |
| Indiana | Legislative Services Agency | `iga.in.gov/pdf-documents/<ga>/<yr>/<chamber>/bills/<bill>/fiscal-notes/...` | Text PDF | Fixed header, prose body | No (site served an empty shell to us; recheck) | B |
| Iowa | LSA Fiscal Services | `legis.iowa.gov/docs/publications/FN/<id>.pdf`, found through the bill book's fiscal call | Text PDF | Prose | No | B |
| Kansas | Division of the Budget | `kslegislature.gov/<biennium>/bills/download/?apn=.../fisc_note_<bill>_00_0000.pdf`, on the bill page | Text PDF letter | Prose | No | B |
| Kentucky | LRC | `apps.legislature.ky.gov/recorddocuments/note/<session>/<bill>/FN.pdf`, on the bill record | Text PDF form | Fixed rows (revenues, expenditures, net) by FY; fund marks are images | No | A-PDF |
| Louisiana | Legislative Fiscal Office | `legis.la.gov/legis/ViewDocument.aspx?d=<id>`, "Fiscal Note" links on BillInfo | Text PDF | Fixed: expenditures and revenues by fund, five FYs | No | A-PDF |
| Maine | Office of Fiscal and Program Review | `legislature.maine.gov/legis/bills/bills_<leg>/fiscalnotes/FN<LD><ver>.htm` | HTML table | Fixed: FY columns, fund rows, when there is a cost | No | A |
| Maryland | Department of Legislative Services | `mgaleg.maryland.gov/<session>/fnotes/bil_000<d>/<bill>.pdf` | Text PDF | Fixed: GF/SF/FF rows, five FYs | No (the URL follows from the bill number) | A-PDF |
| Massachusetts | None in practice | The API's `FiscalAmounts` field was empty on every bill sampled | | | | C |
| Michigan | House and Senate Fiscal Agencies (bill analyses) | `legislature.mi.gov/documents/<session>/billanalysis/...`, the bill page's Analysis list | Text PDF | Prose | No | B |
| Minnesota | Legislative Budget Office | `mn.gov/mmbapps/fnsearchlbo/?number=<bill>&year=<yr>` | Text PDF | Fixed table, in thousands | Linked from the revisor bill page | Link only: the PDFs sit behind a bot challenge |
| Mississippi | None in practice | The bill XML's fiscal note flag was never set in about 170 bills sampled | | | | C |
| Missouri | Oversight Division | `documents.house.mo.gov/billtracking/<session>/fiscal/fispdf/<LR>.ORG.pdf`, named in the bill XML | Text PDF | Fixed: net effect by fund, by FY; some ranges | The bill XML, not read | A-PDF |
| Montana | Governor's budget office | Keyless JSON `getBillFiscalNotes` on `bearbeta.legmt.gov` | Scanned PDF | Only by OCR | No | Link only (no text layer) |
| Nebraska | Legislative Fiscal Office | `nebraskalegislature.gov/FloorDocs/<leg>/PDF/FN/<bill>_<time>.pdf`, via `view_fiscal.php` | Text PDF | Fixed header table, often "See below" | The bill page, not read | B |
| Nevada | Agencies and local governments, collected by LCB | `leg.state.nv.us/Session/<session>/FiscalNotes/<n>.pdf`, the NELIS fiscal notes tab | Text PDF form | Item rows, not funds | No | B |
| New Hampshire | LBA, printed in the bill text | `-FN` bills' text on gc.nh.gov | HTML in the bill text | Fixed rows, often "Indeterminable" | The bill text, not read | A-PDF (fixed table; parser later) |
| New Jersey | Office of Legislative Services, on a committee's request | `pub.njleg.gov/Bills/<session>/<folder>/<n>_E<k>.PDF`, BillWP rows | Text PDF and HTML | Columns change by note; about 7% of bills | `BILLWP.TXT`, skipped today | B |
| New Mexico | Legislative Finance Committee | `nmlegis.gov/Sessions/<session>/firs/<bill>.PDF` | Text PDF | Fixed tables by memory; host unreachable from our network | No | B (recheck) |
| New York | None from a fiscal office | The sponsor memo's one-line "fiscal implications" | | | | C |
| North Carolina | Fiscal Research Division, on request | `ncleg.gov/Sessions/<yr>/FiscalNotes/<chamber>/PDF/<x>FN<n>v<v>.pdf` | Text PDF | Summary table for the General Fund only | No | B |
| North Dakota | Agencies on the Legislative Council's form | `ndlegis.gov/assembly/<leg>/regular/fiscal-notes/<LC>-fn.pdf`, on the bill actions page | Text PDF form | Fixed: three bienniums by General and Other Funds | No | A-PDF |
| Ohio | Legislative Service Commission | `legislature.ohio.gov/download?key=<n>`, the bill's documents page | Text PDF | Prose | No (the SOLAR API has only a local impact flag) | B |
| Oklahoma | Senate and House staff | `oklegislature.gov/cf_pdf/...` | Text PDF | Header lines only | No | C: `robots.txt` disallows all paths |
| Oregon | Legislative Fiscal Office, Legislative Revenue Office | `olis.oregonlegislature.gov/liz/<session>/Downloads/MeasureAnalysisDocument/<id>`, keyless OData `MeasureAnalysisDocuments` | Text PDF | Fixed: per biennium, agency rows by General, Lottery, Other, Federal Funds | No | A-PDF |
| Pennsylvania | House and Senate Appropriations | `palegis.us/WU01/LI/BI/FN/<yr>/0/<bill>P<PN>.pdf`, on the bill page | Text PDF | Cost table by fund and two FYs, some text cells | No | B |
| Puerto Rico | OPAL | Listed on the SUTRA measure page | PDF | Unknown | The SUTRA page | Link only: `robots.txt` disallows `/SutraFilesGen/*` |
| Rhode Island | State Budget Office, on request | No 2025 or 2026 notes found | | | | C |
| South Carolina | Revenue and Fiscal Affairs Office | `scstatehouse.gov/sess<n>/fiscalimpactstatements/<bill> <date> <stage>.pdf`, index `fiscalimpact.php` | Text PDF | Tables vary | No | B |
| South Dakota | LRC | Keyless JSON `sdlegislature.gov/api/Bills/FiscalNotes/<id>`, PDFs on mylrc | Text PDF | Prose; about 3% of bills | No | B |
| Tennessee | Fiscal Review Committee | `capitol.tn.gov/Bills/<ga>/Fiscal/<bill>.pdf` | Text PDF | Fixed headings, short impact block | No | C: `robots.txt` disallows all paths |
| Texas | Legislative Budget Board | The bill history XML lists each version's note; HTML at `ftp.legis.state.tx.us/bills/<session>/fiscalNotes/HTML/...` | HTML | Fixed: net General Revenue impact by FY (`GR_TABLE1`), all funds by fund (`FiscImpOneTbl1`) | Yes: `tx-tlo` reads the bill history XML | A |
| Utah | Legislative Fiscal Analyst | The bill JSON's `billDocs` (`PubFN`) names `pf.utleg.gov/public-web/sessions/<session>/fiscal-notes/<bill>.fn.html` | HTML | Fixed: Revenues and Expenditures by FY and fund | Yes: `ut-legislature` reads the bill JSON | A |
| Vermont | Joint Fiscal Office | `ljfo.vermont.gov/assets/Publications/...`, the bill status page's fiscal tab | Text PDF | Prose | No | B |
| Virginia | Department of Planning and Budget and other agencies | `lis.blob.core.windows.net/files/<id>.PDF`, named in the public history API's `Impact` references | Text PDF | 2026 template: General Fund expenditure grid by agency and FY | The history API, not read | A-PDF |
| Washington | OFM | Decision 0112 | Text PDF | Fixed, parsed | Yes | A (done) |
| West Virginia | Agencies, collected by Legislative Services | `wvlegislature.gov/bill_status/bills_fiscal.cfm` | Unknown | Host refused our connections | No | C until checked from the worker |
| Wisconsin | Agencies on form DOA-2048 | `docs.legis.wisconsin.gov/<yr>/related/fe/<bill>/...` | PDF, early ones scanned | Annual by fund type, checkboxes lost in text | No | B |
| Wyoming | Legislative Service Office | The bill JSON's `fiscalNote` and `fiscalNoteHTML` | HTML | FY-by-fund table when there is an impact; one line otherwise | Yes: `wy-wyoleg` (the field is left out of `select` today) | A |
| Congress | CBO | BILLSTATUS `<cboCostEstimates>`: URL, date, description | PDF and HTML on cbo.gov | Fixed summary table, but cbo.gov blocks automated clients | Yes: the govinfo bill status | Link only |

**Counts (53).** A: 4 to build now (Maine, Texas, Utah, Wyoming), plus Washington. A-PDF: 10 (Alaska, Connecticut, Kentucky, Louisiana, Maryland, Missouri, New Hampshire, North Dakota, Oregon, Virginia). B: 24. Link only: 5 (Colorado, Minnesota, Montana, Puerto Rico, Congress). C: 9 (D.C., Hawaii, Massachusetts, Mississippi, New York, Oklahoma, Rhode Island, Tennessee, West Virginia).

### Sources and rule 1

- The tier A sources are each legislature's own official site, free and keyless. Texas and Wyoming are read through the hosts and calls their adapters already use. Maine's notes are on `legislature.maine.gov`, the host of the Maine adapter. Utah's are on `pf.utleg.gov`, the Legislature's own file host, which the bill JSON names.
- Every other new host (each B and A-PDF state's note host) is a new source under rule 1. We ask the owner before reading it, state by state, with this table. Georgia's OPB and Alaska's agency notes come from executive offices, as Washington's OFM did (approved in decision 0112).
- Link-only and C states are never fetched where `robots.txt` or a bot wall says no (rule 12).

### Storing a note

- A note from any source is a row of `core.fiscal_note_packages`, which gains `source` (`wa-ofm`, `tx-lbb`, `ut-lfa`, `wy-lso`, `me-ofpr`, `us-cbo`, ...) and `source_key` (the source's own name for the note: `89R/HB00002I`), unique together. OFM rows keep OFM's packageId; other rows take ids from a sequence that starts at 1,000,000,000, far above OFM's ids. Status gains `published` for sources with no partial or final stages; parse status gains `link_only` for tier B and link-only notes, which are never shown as zero or as a failed parse. `published_on` becomes nullable: a source that prints no date leaves it empty, and the panel says when Kestrel first found the note.
- Parsed amounts go to `core.fiscal_notes` as for Washington: `{"FY 2026": {"General Revenue Related Funds": 1250000}}`, whole dollars, keyed by the source's own fiscal year label and the fund as printed. **Costs are positive and savings negative,** as in OFM's expenditure tables, so the roll-up adds like with like. A source that prints a net impact where a negative number is a cost (Texas) is stored with its sign turned, and the account says so ("General Revenue Related Funds, net"). Revenue tables are not read, as with OFM.
- A table is trusted only when it adds up, as in decision 0112: fund rows sum to the printed total where one is printed. Otherwise the note is `needs_review` and shows "Not parsed" with its link.
- Raw payloads first (rule 3), 1 request per second and the bot User-Agent (rules 12, 13), recorded fixtures (rule 14).

### The bill page

- Every bill gets the fiscal note section. Its empty line depends on the legislature: a tier A, A-PDF or B legislature with no note yet says the office has not published one; a link-only legislature with no link says the same; a C legislature says plainly that it publishes no fiscal notes (or, for Oklahoma and Tennessee, that its site does not allow automated reading, so Kestrel cannot carry them).
- The roll-up (decision 0248) counts bills of any legislature with a tier A source as it counts Washington's; `outside` is left for legislatures with no parsed source.

## Consequence

- Texas, Utah, Wyoming and Maine get amounts on bill pages; Congress, Colorado, Minnesota, Montana and Puerto Rico get links; the A-PDF states become tier A one parser at a time, each its own task, after the owner approves its host.
- The bill page never leaves a reader guessing whether a legislature publishes fiscal notes.

## Build notes (K-224, tier A)

- One runner, `python -m kestrel_ingest.fiscal.states_live --source tx-lbb|ut-lfa|wy-lso|me-ofpr`, reads the sessions that started in the last two years. Texas lists each session's note folders over FTP (the listing is stored raw too); Utah, Wyoming and Maine are read bill by bill. A bill is due when it has never been checked, changed since its last check, or was last checked seven days ago, so a daily run stays small after the first.
- A session's first read stays a silent backfill until a run finds nothing more due within its limit; only then does the cursor record the first live day, and a note first seen after that is one `fiscal_note.added` event (key `<source>-fiscal-note:<package id>`). A note seen late for an old date is history, not news.
- Texas notes print "Savings/(Cost)": the sign is turned so costs are positive, and the fund name is kept as printed rather than suffixed "net". A Texas note with only the net General Revenue table is `needs_review`.
- Wyoming and Maine notes with a revenue or bond table and no cost table are `needs_review`, not "no impact", and every non-OFM note with figures adds "Table shows cost only; see the official note for revenue."
- A note with no printed date shows "First seen <date>"; the roll-up dates it the same way.
- A legislature without a built source says "Kestrel does not track <state> fiscal notes yet." until its tier is built, rather than claiming its office has published nothing. The panel copy was drafted by Neon and applied verbatim.

## Build notes (K-223, Congress links)

- `python -m kestrel_ingest.fiscal.cbo` reads only the BILLSTATUS payloads stored in R2 (the bulk zips of the current Congress on its first run, then the per-bill files stored since its last run) and writes each `<cboCostEstimates>` item as a `us-cbo` package, `link_only`, keyed `<congress>/<type><number>/<publication id>` because one CBO publication can cover several bills. It fetches nothing.
- Link-only rows write no events and no `core.fiscal_notes` rows, so the roll-up never counts them.
