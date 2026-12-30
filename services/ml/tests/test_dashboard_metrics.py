"""The K-59 dashboard metrics and map figures against fixtures/metrics_seed.sql (Montana), loaded
after the K-11 and K-51 seeds. docs/decisions/0070-dashboard-metrics.md

Uses the scratch-database fixtures of test_dashboards.py, with the third seed added.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from kestrel_ml.dashboards.refresh import refresh_all
from kestrel_ml.dashboards.stem_collision import topic_key
from kestrel_ml.dashboards.topics import TOPICS
from test_dashboards import DB, FIXTURES, SEEDS, TODAY, _admin, _connect, facts, figures, rows

from scripts.testing import scratch_db as scratch_dbs

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def mdb() -> Iterator[str]:
    name = f"{DB}_dm{uuid.uuid4().hex[:8]}"
    _admin(f'create database "{name}" template "{DB}"')
    try:
        su = _connect(name, "kestrel")
        try:
            for seed in (*SEEDS, FIXTURES / "metrics_seed.sql"):
                su.cursor().execute(seed.read_text())
            su.commit()
        finally:
            su.close()
        yield name
    finally:
        scratch_dbs.release(name)


@pytest.fixture
def ml(mdb: str) -> Iterator[Any]:
    conn = _connect(mdb, "kestrel_ml")
    try:
        refresh_all(conn, today=TODAY)
        yield conn
    finally:
        conn.close()


def bills_of(conn: Any, scope: str, panel: str, label: str, measure: str) -> list[str]:
    (ids,) = rows(
        conn,
        "select array(select b.identifier from unnest(f.bill_ids) with ordinality x(id, n)"
        "  join core.bills b on b.id = x.id order by x.n)"
        " from ml.dashboard_figures f where scope = %s and panel = %s and label = %s"
        " and measure = %s",
        (scope, panel, label, measure),
    )[0]
    return ids  # type: ignore[no-any-return]


MT_JUR = "ocd-jurisdiction/country:us/state:mt/government"


def test_housing_topic_is_not_house(mdb: str) -> None:
    """A House-and-public bill is not counted by the Housing topic in the stored counts, the
    topics panel, or the topic leaders (K-1045, decision 0916)."""
    su = _connect(mdb, "kestrel")
    try:
        cur = su.cursor()
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
            " base_number, identifier, title, subjects, classification, stage, introduced_on,"
            " last_action_on, content_hash, changed_at, last_run_id)"
            " values (%s, %s, 'mt-upper', 'SB', 11, 'SB 11',"
            " 'Speaker of the House public facilities',"
            " array['SPEAKER OF THE HOUSE'], array['bill'], 'introduced',"
            " '2025-01-07', '2025-03-12', sha256(convert_to('k1045-sb11', 'UTF8')), now(), 921)"
            " returning id",
            (MT_JUR, "00000000-0000-7000-8000-0000000b2025"),
        )
        bill_id = str(cur.fetchone()[0])
        cur.execute(
            "insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal)"
            " values (%s, %s, 'Frost, Eve', 'primary', 1)",
            (bill_id, "00000000-0000-7000-8000-0000000b0005"),
        )
        su.commit()
    finally:
        su.close()
    ml = _connect(mdb, "kestrel_ml")
    try:
        refresh_all(ml, today=TODAY)
        housing_words = next(t[2] for t in TOPICS if t[0] == "housing")
        stored = rows(
            ml,
            "select query, bills from ml.bill_topic_counts"
            " where topic = 'housing' and jurisdiction_id = %s",
            (MT_JUR,),
        )
        assert [tuple(x) for x in stored] == [(topic_key(housing_words), 10)]
        assert figures(ml, "mt", "topics")[(None, "Housing", "bills")] == 10
        (topic_ids,) = rows(
            ml,
            "select bill_ids from ml.dashboard_figures where scope = 'mt'"
            " and panel = 'topics' and label = 'Housing' and measure = 'bills'",
        )[0]
        assert bill_id not in {str(x) for x in topic_ids}
        leaders = [
            tuple(x)
            for x in rows(
                ml,
                "select split_part(grp, '|', 1), label, measure, value, bill_ids"
                " from ml.dashboard_figures where scope = 'mt' and panel = 'sponsor_success'"
                " and grp like 'housing|%%' order by ord",
            )
        ]
        assert [(kind, label, measure, value) for kind, label, measure, value, _ in leaders] == [
            ("housing", "Eve Frost", "passed_share", 40.0),
            ("housing", "Eve Frost", "sponsored", 5),
        ]
        for _, _, _, _, leader_ids in leaders:
            assert bill_id not in {str(x) for x in leader_ids}
    finally:
        ml.close()


def test_housing_old_topic_key_is_recounted(ml: Any) -> None:
    """A stored Housing row counted with the plain words before the collision marker is recounted
    on the next hourly run (K-1045, decision 0916)."""
    refresh_all(ml, today=TODAY)
    housing_words = next(t[2] for t in TOPICS if t[0] == "housing")
    ml.cursor().execute(
        "update ml.bill_topic_counts set query = %s where topic = 'housing'"
        " and jurisdiction_id = %s",
        (housing_words, MT_JUR),
    )
    ml.commit()
    result = refresh_all(ml, today=TODAY)
    assert result.dashboards == ["mt"]
    stored = rows(
        ml,
        "select query from ml.bill_topic_counts where topic = 'housing' and jurisdiction_id = %s",
        (MT_JUR,),
    )
    assert [tuple(x) for x in stored] == [(topic_key(housing_words),)]
    assert refresh_all(ml, today=TODAY).dashboards == []


def test_topics_match_the_web_list() -> None:
    """The job counts the same bills as the /bills Topic filter (decision 0066)."""
    ts = (ROOT / "apps" / "web" / "lib" / "bill-filters.ts").read_text()
    start = ts.index("export const BILL_TOPICS")
    block = ts[start : ts.index("] as const;", start)]
    web = re.findall(r'\{ value: "([^"]+)", label: "([^"]+)", query: "([^"]+)" \}', block)
    assert tuple(web) == TOPICS
    assert len(TOPICS) == 22


def test_montana_panels(ml: Any) -> None:
    (panels,) = rows(
        ml,
        "select array_agg(panel order by panel) from ml.dashboard_panels where scope = 'mt'",
    )[0]
    assert set(panels) == set(
        [
            "makeup",
            "pace",
            "topics",
            "bottlenecks",
            "passage_time",
            "sponsors",
            "sponsor_success",
            "bipartisan",
            "committees",
            "summary",
        ]
    )


def test_topic_trends(ml: Any) -> None:
    assert figures(ml, "mt", "topics") == {
        (None, "Crime and courts", "bills"): 12,
        (None, "Crime and courts", "share_change"): -20.0,
        (None, "Crime and courts", "acted_7d"): 0,
        (None, "Education", "bills"): 12,
        (None, "Education", "share_change"): -20.0,
        (None, "Education", "acted_7d"): 2,
        (None, "Housing", "bills"): 10,
        (None, "Housing", "share_change"): 25.0,
        (None, "Housing", "acted_7d"): 0,
        (None, "Taxes", "bills"): 6,
        (None, "Taxes", "share_change"): 15.0,
        (None, "Taxes", "acted_7d"): 0,
    }
    # The share change links to the topic's bills this session; moving this week to those acted on.
    assert bills_of(ml, "mt", "topics", "Education", "acted_7d") == ["HB 2", "HB 1"]
    assert len(bills_of(ml, "mt", "topics", "Housing", "share_change")) == 10
    f = facts(ml, "mt", "topics")
    assert f["priorSession"] == "2023 Regular Session"
    assert f["priorThrough"] == "2023-04-26"  # day 114 of each session
    # The topic menu's words, not core.bill_topics: Washington's titles name no topic.
    assert figures(ml, "wa", "topics") == {}


def test_bottlenecks(ml: Any) -> None:
    f = figures(ml, "mt", "bottlenecks")
    stages = {(ch, label): v for (ch, label, m), v in f.items() if m == "bills"}
    assert stages == {
        ("mt-lower", "enacted"): 6,
        ("mt-lower", "in_second_chamber"): 4,
        ("mt-lower", "passed_committee"): 4,
        ("mt-lower", "in_committee"): 16,
        ("mt-upper", "passed_origin"): 4,
        ("mt-upper", "introduced"): 6,
    }
    committees = {k: v for k, v in f.items() if k[2] != "bills"}
    assert committees == {
        ("mt-lower", "Taxation", "referred"): 18,
        ("mt-lower", "Taxation", "reported"): 10,
        ("mt-lower", "Taxation", "reported_share"): 55.6,
        ("mt-lower", "Taxation", "waiting"): 8,
        ("mt-lower", "Judiciary", "referred"): 12,
        ("mt-lower", "Judiciary", "reported"): 4,
        ("mt-lower", "Judiciary", "reported_share"): 33.3,
        ("mt-lower", "Judiciary", "waiting"): 8,
        ("mt-upper", "Finance and Claims", "referred"): 10,
        ("mt-upper", "Finance and Claims", "reported"): 4,
        ("mt-upper", "Finance and Claims", "reported_share"): 40.0,
        ("mt-upper", "Finance and Claims", "waiting"): 6,
    }
    assert bills_of(ml, "mt", "bottlenecks", "Judiciary", "reported") == [
        "HB 22",
        "HB 21",
        "HB 20",
        "HB 19",
    ]
    # Taxation, with more referrals, comes before Judiciary.
    order = rows(
        ml,
        "select label from ml.dashboard_figures where scope = 'mt' and panel = 'bottlenecks'"
        " and measure = 'referred' order by ord",
    )
    assert [x for (x,) in order] == ["Taxation", "Judiciary", "Finance and Claims"]


def test_passage_time(ml: Any) -> None:
    assert figures(ml, "mt", "passage_time") == {
        ("mt-lower", "House of Representatives", "median_days"): 55,
        ("mt-lower", "House of Representatives", "passed"): 10,
        ("mt-upper", "Senate", "median_days"): 10,
        ("mt-upper", "Senate", "passed"): 4,
        (None, "Both chambers", "median_days"): 35,
        (None, "Both chambers", "passed"): 14,
    }


def test_sponsor_success(ml: Any) -> None:
    overall = {
        (ch, label, measure): value
        for ch, label, measure, value in rows(
            ml,
            "select chamber_id, label, measure, value from ml.dashboard_figures"
            " where scope = 'mt' and panel = 'sponsor_success' and grp not like '%%|%%'",
        )
    }
    assert overall[("mt-lower", "Amy Bell", "passed_share")] == 37.5
    assert overall[("mt-lower", "Amy Bell", "sponsored")] == 8
    assert overall[("mt-lower", "Amy Bell", "enacted")] == 2
    assert overall[("mt-lower", "Dora Fox", "passed_share")] == 28.6
    assert overall[("mt-upper", "Eve Frost", "passed_share")] == 40.0
    assert overall[("mt-upper", "Gil Hart", "enacted")] == 0
    # Topic leaders: Education (Bell, 3 of 3, before Dunn by name) and Housing (Frost);
    # nobody has 3 bills on Taxes, and nobody passed a Crime bill.
    leaders = [
        tuple(x)
        for x in rows(
            ml,
            "select split_part(grp, '|', 1), label, measure, value from ml.dashboard_figures"
            " where scope = 'mt' and panel = 'sponsor_success' and grp like '%%|%%' order by ord",
        )
    ]
    assert leaders == [
        ("education", "Amy Bell", "passed_share", 100.0),
        ("education", "Amy Bell", "sponsored", 3),
        ("housing", "Eve Frost", "passed_share", 40.0),
        ("housing", "Eve Frost", "sponsored", 5),
    ]
    people = facts(ml, "mt", "sponsor_success")["people"]
    assert people["00000000-0000-7000-8000-0000000b0001"]["party"] == "Democratic"
    assert facts(ml, "mt", "sponsor_success")["topics"]["housing"] == "Housing"
    # Ranked by share, then bills passed, then name.
    order = rows(
        ml,
        "select label from ml.dashboard_figures where scope = 'mt' and panel = 'sponsor_success'"
        " and chamber_id = 'mt-lower' and measure = 'passed_share' and grp not like '%%|%%'"
        " order by ord",
    )
    assert [x for (x,) in order] == ["Amy Bell", "Carl Dunn", "Dora Fox", "Evan Gale"]


def test_bipartisan(ml: Any) -> None:
    f = figures(ml, "mt", "bipartisan")
    assert f[("mt-lower", "House of Representatives", "bipartisan_share")] == 50.0
    assert f[("mt-lower", "House of Representatives", "multi_sponsor")] == 20
    assert f[("mt-upper", "Senate", "bipartisan_share")] == 100.0
    assert f[(None, "Both chambers", "bipartisan_share")] == 60.0
    assert f[(None, "Both chambers", "multi_sponsor")] == 25
    # Members with five or more bills with cosponsors: the House four; the senators have 3 and 2.
    members = {
        (k[1], k[2]): v
        for k, v in f.items()
        if k[1] not in ("House of Representatives", "Senate", "Both chambers")
    }
    assert members == {
        ("Amy Bell", "bipartisan_share"): 60.0,
        ("Amy Bell", "multi_sponsor"): 5,
        ("Carl Dunn", "bipartisan_share"): 60.0,
        ("Carl Dunn", "multi_sponsor"): 5,
        ("Dora Fox", "bipartisan_share"): 40.0,
        ("Dora Fox", "multi_sponsor"): 5,
        ("Evan Gale", "bipartisan_share"): 40.0,
        ("Evan Gale", "multi_sponsor"): 5,
    }
    assert bills_of(ml, "mt", "bipartisan", "Amy Bell", "bipartisan_share") == [
        "HB 9",
        "HB 5",
        "HB 1",
    ]
    # Washington's sponsors are not matched to members, so there is nothing to count.
    assert figures(ml, "wa", "bipartisan") == {}


def test_summary_has_the_map_figures(ml: Any) -> None:
    s = figures(ml, "mt", "summary")
    assert s[(None, "Bills this session", "introduced")] == 40
    assert s[(None, "Enacted", "enacted")] == 6
    assert s[(None, "Enactment rate", "enactment_rate")] == 15.0
    assert s[(None, "Bills acted on in the last 7 days", "acted_7d")] == 2
    assert s[(None, "Median days to pass the first chamber", "median_days")] == 35
    assert (
        s[(None, "Bipartisan share of bills with two or more sponsors", "bipartisan_share")] == 60.0
    )
    assert s[(None, "Bills with two or more sponsors", "multi_sponsor")] == 25
    assert s[(None, "Housing", "top_topic")] == 25.0
    f = facts(ml, "mt", "summary")
    assert f["topTopic"] == "housing"
    # Bills behind each map figure, for the 20-bill rule.
    assert f["billCounts"]["|median_days"] == 14
    assert f["billCounts"]["|multi_sponsor"] == 25
    assert f["billCounts"]["|top_topic"] == 10
    # Washington: nothing passed its first chamber with a passage action dated, no topic rose.
    assert facts(ml, "wa", "summary")["topTopic"] is None


def test_every_new_number_has_its_bills(ml: Any) -> None:
    """A count equals the bills behind it; a rate, a median, or a change in share links to the
    bills it is about."""
    figs = rows(
        ml,
        "select scope, panel, measure, value, cardinality(bill_ids) from ml.dashboard_figures"
        " where panel in ('topics', 'bottlenecks', 'passage_time', 'sponsor_success',"
        " 'bipartisan') or measure in ('median_days', 'multi_sponsor', 'bipartisan_share',"
        " 'top_topic')",
    )
    assert len(figs) > 50
    for scope, panel, measure, value, n in figs:
        assert n is not None, (scope, panel, measure)
        if measure in (
            "bills",
            "referred",
            "reported",
            "waiting",
            "sponsored",
            "enacted",
            "passed",
            "multi_sponsor",
            "acted_7d",
        ):
            assert value == n, (scope, panel, measure)
        else:
            assert n > 0 or value <= 0, (scope, panel, measure)


def test_refresh_is_stable(mdb: str, ml: Any) -> None:
    first = rows(ml, "select id, value from ml.dashboard_figures where scope = 'mt' order by id")
    refresh_all(ml, today=TODAY)
    assert (
        rows(ml, "select id, value from ml.dashboard_figures where scope = 'mt' order by id")
        == first
    )
