"""Record the executive order test fixtures once from the live sources (AGENTS.md rule 14).

    python -m kestrel_ingest.orders.record services/ingest/tests/fixtures/orders

Writes each payload to a file and `manifest.json`, which maps each file to the URL it came from,
so the tests replay the pipeline with the real URLs and never call a source. The list pages are
small (5 federal orders a page) to keep the files well under 1 MB; the live run asks for 1,000.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlencode

from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, PoliteClient
from kestrel_ingest.orders import (
    ak,
    al,
    ar,
    az,
    ca,
    ct,
    de,
    federal,
    fl,
    ga,
    hi,
    ia,
    la,
    md,
    mi,
    mo,
    mt,
    nc,
    ne,
    nj,
    nm,
    nv,
    ny,
    pr,
    sc,
    sd,
    sources,
    ut,
    va,
    vt,
    wa,
    wi,
    wv,
)
from kestrel_ingest.orders.snapshot import ListPage

# Two orders that later orders revoked, to show the status rule (decision 0071).
FEDERAL_REVOKED = ("14120", "13990")

# One PDF per state adapter, chosen to stay under the 1 MB file limit (decision 0596).
STATE_PDFS = {
    "ne": (sources.NE_LIST, ne.parse_list, "20-01"),
    "nj": (sources.NJ_LIST, nj.parse_list, "32"),
    "mt": (sources.MT_LIST, mt.parse_list, "6-2026"),
    "sd": (sources.SD_LIST, sd.parse_list, "2026-01"),
    "sc": (sources.SC_LIST, sc.parse_list, "2026-30"),
    "ut": (sources.UT_LIST, ut.parse_list, "2026-01"),
    "wv": (sources.WV_LIST, wv.parse_list, "1-25"),
}

# The lists added by K-567 and K-571: four page with ?page=N; the rest have one page.
# The paged lists are recorded in full, so the loader can replay the whole first run (K-569):
# (parse, first page URL, the page URL builder, one PDF's number).
PAGED_PDFS = {
    "ct": (ct.parse_list, sources.ct_list_url(1), sources.ct_list_url, "26-3"),
    "hi": (hi.parse_list, sources.hi_list_url(1), sources.hi_list_url, "24-06"),
}

# Batch 4 (decision 0606): each list's first page, second page, and one document. The numbers
# are the order whose file the parser test reads; the detail files exist because three states
# list an HTML article rather than a PDF.
BATCH4_LISTS = {
    "pr": (sources.PR_LIST, pr.parse_list, "OE-2026-056", "pdf"),
    "al": (sources.AL_LIST, al.parse_list, "746", "html"),
    "ak": (sources.AK_LIST, ak.parse_list, "364", "html"),
    "ar": (sources.AR_LIST, ar.parse_list, "26-16", "html"),
}
CA_FIXTURE_PER_PAGE = 5
CA_PROC_FROM = "2024-09-01T00:00:00"
CA_PROC_TO = "2024-09-10T00:00:00"

# The lists added by K-567: three page with ?page=N; Virginia and Wisconsin have one page.
STATE_PAGES = {
    "mo": (sources.MO_LIST, mo.parse_list, "26-22", sources.mo_list_url),
    "ny": (sources.NY_LIST, ny.parse_list, "66", sources.ny_list_url),
    "nc": (sources.NC_LIST, nc.parse_list, "42", sources.nc_list_url),
    "vt": (sources.VT_LIST, vt.parse_list, "04-26", sources.vt_list_url),
}
STATE_ONE_PAGE = {
    "va": (sources.VA_LIST, va.parse_list, "EO-23"),
    "wi": (sources.WI_LIST, wi.parse_list, "280"),
}


def main(out: Path) -> None:
    client = PoliteClient(FIXTURE_RECORDING_USER_AGENT)
    manifest: dict[str, str] = {}

    def save(name: str, url: str) -> bytes:
        resp = client.get(url)
        if resp.status != 200:
            raise RuntimeError(f"{url}: HTTP {resp.status}")
        (out / name).parent.mkdir(parents=True, exist_ok=True)
        (out / name).write_bytes(resp.body)
        manifest[name] = url
        print(f"{name}: {len(resp.body)} bytes")
        return resp.body

    first = save("federal/list-1.json", sources.federal_list_url(per_page=5))
    page = federal.parse_list(first)
    assert page.next_url
    save("federal/list-2.json", page.next_url)
    numbers = "&".join(
        f"conditions%5Bexecutive_order_numbers%5D%5B%5D={n}" for n in FEDERAL_REVOKED
    )
    save("federal/revoked.json", sources.federal_list_url(per_page=5) + "&" + numbers)
    for order in page.orders[:2]:
        assert order.text_url
        save(f"federal/text-{order.number}.txt", order.text_url)

    pages = [0, 21]
    for n in pages:
        body = save(f"wa/list-{n}.html", sources.wa_list_url(n))
        orders = wa.parse_list(body, sources.wa_list_url(n)).orders
        assert orders and orders[0].text_url
        save(f"wa/order-{orders[0].number}.pdf", orders[0].text_url)

    for code, (url, parse, number) in STATE_PDFS.items():
        body = save(f"{code}/list.html", url)
        order = next(o for o in parse(body, url).orders if o.number == number)
        assert order.text_url
        save(f"{code}/order-{order.number}.pdf", order.text_url)

    # K-570 batch 6: five more lists, one text fixture each. Louisiana, Nevada, and New Mexico
    # have no date on the list, so their loader reads the text fixture for the date.
    ia_body = save("ia/list.html", sources.IA_LIST)
    ia_row = next(o for o in ia.parse_list(ia_body, sources.IA_LIST).orders if o.number == "5")
    assert ia_row.text_url
    save("ia/order-05.pdf", ia_row.text_url)

    la_body = save("la/list.html", sources.LA_LIST)
    la_row = la.parse_list(la_body, sources.LA_LIST).rows[0]
    save("la/order-26-001.docx", la_row.text_url)

    md_url = sources.MD_LIST
    md_page = md.parse_list(save("md/list.html", md_url), md_url)
    assert md_page.next_url
    md_second = md.parse_list(save("md/list-1.html", md_page.next_url), md_page.next_url)
    assert md_second.next_url
    save("md/list-2.html", md_second.next_url)
    md_row = next(o for o in md_page.orders if o.number == "01.01.2026.22")
    assert md_row.text_url
    save("md/order-1148.pdf", md_row.text_url)

    nv_page = nv.parse_list(save("nv/list-2026.html", sources.nv_list(2026)), sources.nv_list(2026))
    assert nv_page.next_url
    save("nv/list-2025.html", nv_page.next_url)
    nv_row = next(r for r in nv_page.rows if r.number == "2026-005")
    save("nv/detail-2026-005.html", nv_row.text_url)

    nm_page = nm.parse_list(save("nm/list.html", sources.NM_LIST), sources.NM_LIST)
    assert nm_page.next_url
    save("nm/archive.html", nm_page.next_url)
    nm_row = next(r for r in nm_page.rows if r.number == "2026-050")
    save("nm/order-2026-050.pdf", nm_row.text_url)
    nm_scan = next(r for r in nm_page.rows if r.number == "2025-001")
    save("nm/order-2025-001.pdf", nm_scan.text_url)

    for code, (parse_page, first_url, page_url, number) in PAGED_PDFS.items():
        first_body = save(f"{code}/list-1.html", first_url)
        first_page = parse_page(first_body, first_url)
        orders = list(first_page.orders)
        for n in range(2, first_page.last_page + 1):
            page_body = save(f"{code}/list-{n}.html", page_url(n))
            orders += parse_page(page_body, page_url(n)).orders
        order = next(o for o in orders if o.number == number)
        assert order.text_url
        save(f"{code}/order-{order.number}.pdf", order.text_url)

    # K-566 batch 2: the first two pages and one order's detail page or PDF from each. Michigan
    # has no date on its list, so one PDF from each page shows the date and the no-date skip.
    def save_pages(
        url: str,
        parse: Callable[[bytes, str], ListPage],
        first: str,
        second: str,
        number: str,
        text: str,
    ) -> None:
        page = parse(save(first, url), url)
        assert page.next_url
        save(second, page.next_url)
        order = next(o for o in page.orders if o.number == number)
        assert order.text_url
        save(text, order.text_url)

    save_pages(
        sources.AZ_LIST,
        az.parse_list,
        "az/list-1.html",
        "az/list-2.html",
        "2026-03",
        "az/detail-2026-03.html",
    )
    save_pages(
        sources.DE_LIST,
        de.parse_list,
        "de/list-1.html",
        "de/list-2.html",
        "29",
        "de/order-29.pdf",
    )
    save_pages(
        sources.FL_LIST,
        fl.parse_list,
        "fl/list-1.html",
        "fl/list-2.html",
        "2026-258",
        "fl/order-2026-258.pdf",
    )
    save_pages(
        sources.ga_list(2026),
        ga.parse_list,
        "ga/list-2026.html",
        "ga/list-2025.html",
        "12.04.26.01",
        "ga/order-12042601.pdf",
    )

    mi_first = save("mi/list-2026.html", sources.MI_LIST)
    mi_page = mi.parse_list(mi_first, sources.MI_LIST)
    assert mi_page.next_url
    mi_second = save("mi/list-2025.html", mi_page.next_url)
    mi_older = mi.parse_list(mi_second, mi_page.next_url)
    mi_pages: list[tuple[mi.MiPage, tuple[str, ...]]] = [
        (mi_page, ("2026-1",)),
        (mi_older, ("2025-1", "2025-2", "2025-3")),
    ]
    for listing, wanted in mi_pages:
        for number in wanted:
            row = next(r for r in listing.rows if r.number == number)
            save(f"mi/order-{number}.pdf", row.text_url)

    for code, (url, parse, number, kind) in BATCH4_LISTS.items():
        body = save(f"{code}/list.html", url)
        page = parse(body, url)
        assert page.next_url
        save(f"{code}/list-2.html", page.next_url)
        order = next(o for o in page.orders if o.number == number)
        document = order.text_url if kind == "pdf" else order.source_url
        assert document
        save(f"{code}/order-{order.number}.{kind}", document)

    ca_url = sources.ca_list_url(1, CA_FIXTURE_PER_PAGE)
    ca_body = save("ca/list-1.json", ca_url)
    ca_page = ca.parse_list(ca_body, ca_url)
    assert ca_page.next_url
    save("ca/list-2.json", ca_page.next_url)
    ca_order = next(o for o in ca_page.orders if o.text_url)
    assert ca_order.text_url
    save(f"ca/order-{ca_order.number}.pdf", ca_order.text_url)
    proc_url = f"{sources.CA_API}?" + urlencode(
        [
            ("categories", "27"),
            ("per_page", str(CA_FIXTURE_PER_PAGE)),
            ("after", CA_PROC_FROM),
            ("before", CA_PROC_TO),
            ("_fields", sources.CA_FIELDS),
        ]
    )
    save("ca/proclamation.json", proc_url)

    for code, (url, parse, number, pager) in STATE_PAGES.items():
        first = save(f"{code}/list.html", url)
        save(f"{code}/list-1.html", pager(1))
        order = next(o for o in parse(first, url).orders if o.number == number)
        link = order.text_url or order.source_url
        suffix = ".pdf" if link.lower().endswith(".pdf") else ".html"
        save(f"{code}/order-{order.number}{suffix}", link)

    for code, (url, parse, number) in STATE_ONE_PAGE.items():
        body = save(f"{code}/list.html", url)
        order = next(o for o in parse(body, url).orders if o.number == number)
        save(f"{code}/order-{order.number}.pdf", order.text_url or order.source_url)

    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
