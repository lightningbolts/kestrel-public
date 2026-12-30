# Executive order fixtures (K-60)

Recorded once from the live sources with `python -m kestrel_ingest.orders.record` on
2026-11-22. `manifest.json` maps each file to the URL it came from. Tests never call a source
(AGENTS.md rule 14).

One file is not a recording: `wa/list-0-after.html` is `wa/list-0.html` with one change, the
status of order 26-06 set from Active to Rescinded, for the change-detection test (the "after"
half of a before-and-after pair).

`federal/skipped.json` was recorded on 2026-11-27 for K-180 from the documents endpoint, which
takes several document numbers at once: one numbered order (14438) and three documents the list
returns without an order number, two unnumbered acquisition orders and a correction.

K-169 batch 1 added four state lists on 2026-12-05: `ne/list.html`, `nj/list.html`,
`mt/list.html`, and `sd/list.html`, with one PDF from each. Each state's `list-after.html` is a
byte-for-byte copy of its list with one title changed for the change-detection test. The four
PDFs stay under 1 MB: Nebraska's 20-01, New Jersey's 32, Montana's 6-2026, and South Dakota's
2026-01. South Dakota's PDF is a scan with no text layer, so its text fixture exercises the
"no text" path. Nebraska's newer PDFs are AES-encrypted and need a package Kestrel does not
depend on, so the fixture uses 20-01, which pypdf reads.

K-570 batch 6 added five state lists on 2026-12-06: `ia/list.html`, `la/list.html`,
`md/list.html` (with `md/list-1.html` and `md/list-2.html`), `nv/list-2026.html` (with
`nv/list-2025.html`), and `nm/list.html` (with `nm/archive.html`). Each `list-after.html` is a
byte-for-byte copy with one title changed for the change-detection test. The text fixtures are
Iowa's order 05 PDF, Louisiana's 26-001 DOCX, Maryland's 1148 PDF, Nevada's 2026-005 detail page,
and New Mexico's 2026-050 PDF. New Mexico's 2025-001 PDF is a scan with no text layer, so it
shows the `no_date` skip. All files stay under 1 MB.

K-569 batch 5 added Connecticut and Hawaii on 2026-12-05. Connecticut pages 10 articles at a
time, so `ct/list-1.html` through `ct/list-23.html` are the whole 230-order list (1971-2026);
`ct/order-26-3.pdf` is one order. Hawaii pages 10 posts at a time, so `hi/list-1.html` through
`hi/list-3.html` are the whole 22-order list; `hi/order-24-06.pdf` is one order. Each state's
`list-1-after.html` is a byte-for-byte copy of `list-1.html` with one title changed for the
change-detection test. Idaho, Illinois, and Indiana are not here: decision 0607 records why
their lists could not be built.

K-566 batch 2 added five paged state lists on 2026-12-06, each with two pages and a hand-edited
`list-after.html` (one title changed): Arizona (`az/list-1.html`, `az/list-2.html`),
Delaware (`de/list-1.html`, `de/list-2.html`), Florida (`fl/list-1.html`, `fl/list-2.html`,
`fl/list-last.html`), Georgia (`ga/list-2026.html`, `ga/list-2025.html`), and Michigan
(`mi/list-2026.html`, `mi/list-2025.html`). Florida asks for every year (`field_date_value=All`),
so the last recorded page (`fl/list-last.html`, 2019) proves the two-digit older numbers parse.
Arizona's text is the order's detail page (`az/detail-2026-03.html`), not a
PDF, because its download link carries a token. The other states' text is one PDF: Delaware's
29, Florida's 2026-258, Georgia's 12.04.26.01, and Michigan's 2026-1 and 2025-1/2/3. Georgia's
PDF is a scan, so its text fixture exercises the "no text" path. Michigan's list has no date
column, so `mi/order-2025-2.pdf` has no "Date:" line and exercises the `no_date` skip. Every file
is under 1 MB.

K-568 batch 4 added five lists on 2026-12-05, each with its second pager page and one detail
file: `pr/list.html` and `pr/list-2.html` (Webflow, 50 a page), `al/list.html` and
`al/list-2.html` (WordPress, 10 a page), `ak/list.html` and `ak/list-2.html` (Divi, 50 a page),
`ar/list.html` and `ar/list-2.html` (Elementor, 10 a page), and `ca/list-1.json` and
`ca/list-2.json` (WordPress REST, five a page in the fixture, 100 in a run). Puerto Rico's
`pr/order-OE-2026-056.pdf` and California's `ca/order-N-9-26.pdf` exercise the PDF reader;
Alabama's, Alaska's, and Arkansas's lists link an HTML detail page instead, recorded as
`al/order-746.html`, `ak/order-364.html`, and `ar/order-26-16.html`. California's
`ca/proclamation.json` is a dated slice of the same REST list holding a numbered proclamation,
so the parser test can check `order_type`. Each state's `list-after` file is a copy of its first
list with one title changed, as batch 1's are. All fixtures stay under 1 MB.

K-567 batch 2 added five state lists on 2026-12-05: `mo/list.html` and `list-1.html`,
`ny/list.html` and `list-1.html`, `nc/list.html` and `list-1.html`, `va/list.html`, and
`wi/list.html`, with a second pager page where the list pages. Each state's `list-after.html`
changes one order's title for change detection. `mo/order-26-22.html` and `nc/order-42.html` are
the orders' official pages on the Secretary of State and Governor sites; `ny/order-66.pdf`,
`va/order-EO-23.pdf`, and `wi/order-280.pdf` are the official PDFs. The New York and Wisconsin
PDFs are scans with no text layer, and the Virginia PDF carries its text. North Carolina's list
also holds Council of State concurrence documents, which are not orders; the fixtures keep them
so the parser's skip count is exercised. Wisconsin's table holds COVID-19 emergency orders,
which are not executive orders, for the same reason, and labels two rows #269; the older one's
PDF is EO268.

K-571 batch 7 added four state lists on 2026-12-05: `sc/list.html`, `ut/list.html`,
`vt/list.html` and `list-1.html`, and `wv/list.html`. Each state's `list-after.html` changes one
order's title for change detection. `sc/order-2026-30.pdf` and `wv/order-1-25.pdf` are the
official PDFs and are scans with no text layer; `ut/order-2026-01.pdf` carries its text.
`vt/order-04-26.html` is the order's official page on the Governor's site, not a PDF. South
Carolina's list changes from paragraphs to `<br>`-separated rows partway through, so its fixture
keeps both shapes; 60 older rows print no date and exercise the `no_date` skip. Utah prints no
number on some rows (20, including all of 2021) and mislabels its 2022 orders as 2023, so its
fixture exercises both the `no_number` skip and the `duplicate_number` count. Vermont's first two
cards print the title only in the page slug, and its second page lists seven documents under the
one `03-23` number, so that page exercises the `duplicate_number` count too. North Dakota is not
in the fixtures: its list prints no date and its sampled PDFs are scans, so decision 0609 leaves
it out.
