"""The 22 fixed bill topics (decision 0066), as word queries over core.bills.search.

A copy of BILL_TOPICS in apps/web/lib/bill-filters.ts, so the dashboard job counts the same bills
the /bills Topic filter lists. tests/test_dashboard_metrics.py fails when the two differ.
"""

from __future__ import annotations

# (value, label, to_tsquery text in the english configuration)
TOPICS: tuple[tuple[str, str, str], ...] = (
    (
        "agriculture",
        "Agriculture",
        "agriculture | agricultural | farm | farmer | livestock | crop | ranch | pesticide | dairy",
    ),
    (
        "behavioral-health",
        "Behavioral health",
        "mental | behavioral | substance | addiction | opioid | suicide",
    ),
    (
        "budget",
        "Budget and spending",
        "appropriation | budget | fiscal | supplemental",
    ),
    (
        "business",
        "Business and consumers",
        "business | commerce | corporation | consumer | merchant | franchise",
    ),
    (
        "children",
        "Children and families",
        "child | children | family | parent | foster | adoption | juvenile | custody | childcare",
    ),
    (
        "civil-rights",
        "Civil rights",
        "discrimination | civil <-> right | harassment | equity | disability",
    ),
    (
        "crime",
        "Crime and courts",
        "crime | criminal | court | sentence | prison | police | felony | offender | "
        "prosecutor | jail | judge",
    ),
    (
        "education",
        "Education",
        "school | education | student | teacher | university | college | tuition | classroom",
    ),
    (
        "elections",
        "Elections",
        "election | voter | ballot | voting | campaign | candidate | redistricting",
    ),
    (
        "energy",
        "Energy and utilities",
        "energy | electricity | electric | utility | solar | renewable | nuclear | pipeline",
    ),
    (
        "environment",
        "Environment",
        "environment | environmental | pollution | climate | emission | wildlife | "
        "conservation | recycling | waste",
    ),
    (
        "firearms",
        "Firearms",
        "firearm | gun | weapon | ammunition",
    ),
    (
        "health",
        "Health care",
        "health | medical | hospital | medicaid | medicare | physician | pharmacy | "
        "nurse | patient | disease",
    ),
    (
        "housing",
        "Housing",
        "rent | rental | landlord | tenant | homeless | homelessness | mortgage | "
        "zoning | dwelling | multifamily | (housing & (affordable | shortage | "
        "development | unit | authority | middle | social | public | supply))",
    ),
    (
        "immigration",
        "Immigration",
        "immigration | immigrant | citizenship | visa | refugee | asylum",
    ),
    (
        "insurance",
        "Insurance",
        "insurance | insurer",
    ),
    (
        "labor",
        "Labor and jobs",
        "employment | employee | employer | wage | worker | labor | union | "
        "unemployment | workplace",
    ),
    (
        "taxes",
        "Taxes",
        "tax | taxes | taxation | levy",
    ),
    (
        "technology",
        "Technology and privacy",
        "privacy | data <-> privacy | personal <-> data | data <-> broker | internet | "
        "broadband | cybersecurity | artificial <-> intelligence | technology | online | "
        "software",
    ),
    (
        "transportation",
        "Transportation",
        "transportation | highway | road | vehicle | traffic | transit | driver | "
        "motor | rail | airport",
    ),
    (
        "tribal",
        "Tribal affairs",
        "tribal | tribe",
    ),
    (
        "veterans",
        "Veterans and military",
        "veteran | military | armed <-> force | national <-> guard",
    ),
)
