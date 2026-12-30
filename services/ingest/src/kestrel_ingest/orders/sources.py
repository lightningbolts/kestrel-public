"""The executive order sources (K-60, decision 0071). URLs only; no parsing here.

* Federal: the Federal Register API, which needs no key. One list request returns up to 1,000
  orders with the fields below, so the whole list since 1994 is two requests. Each order's full
  text is one plain-text file on the same host.
* Washington: the Governor's executive order table, 25 rows a page, every governor and every
  status. Each order's text is a PDF on the same host.
* Nebraska, New Jersey, Montana, and South Dakota: one static list page each, text from the
  order's PDF (K-169, decision 0596).
* Connecticut and Hawaii: paged static lists, text from the order's PDF (K-569, decision 0607).
* Arizona, Delaware, Florida, Georgia, and Michigan: paged lists (a Drupal pager, a WordPress
  archive, a views pager, a page per year, and a year menu), text from the detail page or PDF
  (K-566, decision 0604).
* Puerto Rico, Alabama, Alaska, Arkansas, and California: one list each (K-568, decision 0606).
  Puerto Rico and California link the order's PDF; the other three list an HTML detail page.
* Missouri, New York, North Carolina, Virginia, and Wisconsin (K-567, decision 0605). Missouri,
  New York, and North Carolina page their lists; Virginia and Wisconsin have one page each.
* South Carolina, Utah, Vermont, and West Virginia (K-571, decision 0609). Vermont pages its
  list; the other three have one page each. Utah asks for a 10-second crawl delay, which the
  shared Fetcher reads from robots.txt and honors.
"""

from __future__ import annotations

from datetime import date
from urllib.parse import urlencode

FEDERAL_ADAPTER = "federal-register-eo"
WA_ADAPTER = "wa-governor-eo"
NE_ADAPTER = "ne-governor-eo"
NJ_ADAPTER = "nj-governor-eo"
MT_ADAPTER = "mt-governor-eo"
SD_ADAPTER = "sd-governor-eo"
IA_ADAPTER = "ia-governor-eo"
LA_ADAPTER = "la-governor-eo"
MD_ADAPTER = "md-governor-eo"
NV_ADAPTER = "nv-governor-eo"
NM_ADAPTER = "nm-governor-eo"
CT_ADAPTER = "ct-governor-eo"
HI_ADAPTER = "hi-governor-eo"
AZ_ADAPTER = "az-governor-eo"
DE_ADAPTER = "de-governor-eo"
FL_ADAPTER = "fl-governor-eo"
GA_ADAPTER = "ga-governor-eo"
MI_ADAPTER = "mi-governor-eo"
PR_ADAPTER = "pr-governor-eo"
AL_ADAPTER = "al-governor-eo"
AK_ADAPTER = "ak-governor-eo"
AR_ADAPTER = "ar-governor-eo"
CA_ADAPTER = "ca-governor-eo"
MO_ADAPTER = "mo-governor-eo"
NY_ADAPTER = "ny-governor-eo"
NC_ADAPTER = "nc-governor-eo"
VA_ADAPTER = "va-governor-eo"
WI_ADAPTER = "wi-governor-eo"
SC_ADAPTER = "sc-governor-eo"
UT_ADAPTER = "ut-governor-eo"
VT_ADAPTER = "vt-governor-eo"
WV_ADAPTER = "wv-governor-eo"

FEDERAL_API = "https://www.federalregister.gov/api/v1/documents.json"
FEDERAL_FIELDS = (
    "document_number",
    "executive_order_number",
    "title",
    "signing_date",
    "publication_date",
    "president",
    "html_url",
    "raw_text_url",
    "pdf_url",
    "executive_order_notes",
    "citation",
)
# The API's largest page.
FEDERAL_PER_PAGE = 1000


def federal_list_url(per_page: int = FEDERAL_PER_PAGE) -> str:
    """The first page of every executive order, newest first. Later pages come from the
    response's next_page_url."""
    params: list[tuple[str, str]] = [
        ("conditions[presidential_document_type]", "executive_order"),
        ("conditions[type][]", "PRESDOCU"),
        ("order", "newest"),
        ("per_page", str(per_page)),
    ]
    params += [("fields[]", f) for f in FEDERAL_FIELDS]
    return f"{FEDERAL_API}?{urlencode(params)}"


WA_HOST = "https://governor.wa.gov"
WA_LIST = f"{WA_HOST}/office-governor/office/official-actions/executive-orders"


def wa_list_url(page: int) -> str:
    """One page of the table, every governor and every status (the page's own filter values)."""
    query = {"governor": "All", "field_executive_order_status_target_id": "All"}
    if page:
        query["page"] = str(page)
    return f"{WA_LIST}?{urlencode(query)}"


# The four single-page state lists added by K-169 batch 1 (decision 0596).
NE_LIST = "http://govdocs.nebraska.gov/docs/pilot/pubs/eoindex.html"
NJ_LIST = "https://www.nj.gov/infobank/eo/057sherrill/approved/eo_archive.shtml"
MT_LIST = "https://gov.mt.gov/Documents/GovernorsOffice/executiveorders/"
SD_LIST = "https://sdsos.gov/general-information/executive-actions/executive-orders/search/"

# The five state lists added by K-570 batch 6 (decision 0608). Iowa carries its dates in the
# prose and Maryland pages with them on the list; Louisiana, Nevada, and New Mexico read the date
# from each order's own document.
IA_LIST = "https://governor.iowa.gov/meet-governor-kim-reynolds/executive-orders"
LA_LIST = "https://doa.la.gov/doa/osr/executive-orders/"
MD_LIST = "https://governor.maryland.gov/official-actions/executive-orders"


def nv_list(year: int) -> str:
    """Nevada's list for one year: each year has its own page (K-685)."""
    return f"https://www.gov.nv.gov/executive-actions/executive-orders/{year}-executive-orders/"


NM_LIST = "https://www.governor.state.nm.us/about-the-governor/executive-orders/"

# The two paged state lists added by K-169 batch 5 (decision 0607). Connecticut pages with
# ?Page=N, ten articles a page; Hawaii is a WordPress category with /page/N/.
CT_LIST = "https://portal.ct.gov/governor/governors-actions/executive-orders"
HI_LIST = "https://governor.hawaii.gov/category/newsroom/executive-orders/"


def ct_list_url(page: int) -> str:
    """One page of the article list, ten orders a page."""
    return f"{CT_LIST}?{urlencode({'Page': page})}"


def hi_list_url(page: int) -> str:
    """One page of the category, ten posts a page (the first page has no /page/1/)."""
    return HI_LIST if page <= 1 else f"{HI_LIST}page/{page}/"


# The paged state lists added by K-566 batch 2 (decision 0604).
AZ_LIST = "https://azgovernor.gov/executive-orders"
DE_LIST = "https://governor.delaware.gov/executive-orders/"
FL_LIST = "https://www.flgov.com/eog/news/executive-orders?field_date_value=All"


def ga_list(year: int) -> str:
    """Georgia's list for one year: each year has its own page (K-685)."""
    return f"https://gov.georgia.gov/executive-action/executive-orders/{year}"


def list_years(today: date) -> list[int]:
    """The year pages to read for a state that lists orders by year: this year's, and in January
    last year's too, so an order listed late and a new year's first orders are both read. A
    fixed year would stop reading new orders on January 1 (K-685, decision 0679)."""
    return [today.year - 1, today.year] if today.month == 1 else [today.year]


MI_LIST = "https://legislature.mi.gov/Laws/ExecutiveOrders"

# The five lists added by K-568 batch 4 (decision 0606). Each pages with its own pager.
PR_LIST = "https://www.estado.pr.gov/ordenes-ejecutivas"
AL_LIST = "https://governor.alabama.gov/newsroom/category/executive-orders/"
AK_LIST = "https://gov.alaska.gov/administrative-orders/"
AR_LIST = "https://governor.arkansas.gov/newsroom/?_post_type=executive_orders"
CA_API = "https://www.gov.ca.gov/wp-json/wp/v2/posts"
CA_FIELDS = "id,date,link,title,content,categories"
CA_PER_PAGE = 100
# Arkansas prints "Crawl-delay: 10" for bingbot; the adapter waits 10 seconds between pages
# anyway, because the site asks crawlers not to hurry (decision 0606).
AR_DELAY = 10.0


def ca_list_url(page: int = 1, per_page: int = CA_PER_PAGE) -> str:
    """One page of California's WordPress posts in the executive-orders category, newest first.

    The RSS feed and the archive list carry no order number, so the adapter reads the same
    site's WP REST JSON for the category; each item's body holds the number (decision 0606).
    """
    params: list[tuple[str, str]] = [
        ("categories", "27"),
        ("per_page", str(per_page)),
        ("_fields", CA_FIELDS),
    ]
    if page > 1:
        params.append(("page", str(page)))
    return f"{CA_API}?{urlencode(params)}"


# The five state lists added by K-567 (decision 0605). Missouri, New York, and North Carolina
# page their list with ?page=N; Virginia and Wisconsin have one page each.
MO_HOST = "https://governor.mo.gov"
MO_LIST = f"{MO_HOST}/actions/executive-orders"
NY_LIST = "https://www.governor.ny.gov/executiveorders"
NC_LIST = "https://governor.nc.gov/news/executive-orders"
VA_LIST = "https://www.governor.virginia.gov/executive-actions/"
WI_LIST = "https://evers.wi.gov/Pages/Newsroom/Executive-Orders.aspx"

# The four lists added by K-571 (decision 0609). Vermont pages its list with ?page=N; South
# Carolina, Utah, and West Virginia have one page each.
SC_LIST = "https://governor.sc.gov/executive-branch/executive-orders"
UT_LIST = "https://governor.utah.gov/executive-orders/"
VT_LIST = "https://governor.vermont.gov/document-types/executive-orders"
WV_LIST = "https://governor.wv.gov/executive-orders"


def mo_list_url(page: int) -> str:
    return MO_LIST + (f"?page={page}" if page else "")


def ny_list_url(page: int) -> str:
    return NY_LIST + (f"?page={page}" if page else "")


def nc_list_url(page: int) -> str:
    return NC_LIST + (f"?page={page}" if page else "")


def vt_list_url(page: int) -> str:
    return VT_LIST + (f"?page={page}" if page else "")
