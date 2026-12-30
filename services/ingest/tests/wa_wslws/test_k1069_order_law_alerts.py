# ruff: noqa: F811  (the K-08 fixtures imported below are used as test arguments)
"""K-1069 alerts on executive orders and changed code sections (decision 0933): written by the
loaders' own store functions, once, never for history or a backfill, one alert for each part of a
code, and matched for a follow of a section or of anything above it."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

import pytest
from kestrel_ingest.alerts import rule_match
from kestrel_ingest.orders import store as orders
from kestrel_ingest.orders.snapshot import OrderSnap
from kestrel_ingest.pipeline.reference import ensure_wa
from kestrel_ingest.pipeline.runs import start_run
from kestrel_ingest.statutes import store as statutes
from kestrel_ingest.statutes.wa_rcw import Section

from .test_k08_alerts import _all, _one, admin, dispatcher  # noqa: F401
from .test_k944_rule_alerts import TZ, WA, follow, member, rule

ORDERS = ["order.signed", "order.status"]
TODAY = datetime.now(TZ).date()


def snap(number: str, signed: date = TODAY, status: str = "in_effect") -> OrderSnap:
    return OrderSnap(
        number=number, title="Flood recovery", signed_on=signed, status=status,
        issued_by="Bob Ferguson", source_url="https://example.test/order",
        source_status=None, notes=None, published_on=None, citation=None, text_url=None,
    )  # fmt: skip


def raw(conn: Any, run: int) -> int:
    return int(
        _one(
            conn,
            "insert into ingest.raw_objects (run_id, source, url, bytes, sha256, object_key)"
            " values (%s, 'k1069', 'https://example.test/o', 1, sha256('o'), 'k1069') returning id",
            (run,),
        )
    )


def sent(admin: Any) -> list[tuple[str, str, str]]:
    return [
        (str(t), str(d), str(p))
        for t, d, p in _all(
            admin, "select title, detail, path from app.rule_deliveries order by id"
        )
    ]


def live(conn: Any, kind: str = "live") -> int:
    ensure_wa(conn, "2027-2028")
    conn.commit()
    return int(start_run(conn, "k1069", WA, kind))


def test_a_new_order_and_a_status_change_each_alert_once(
    conn: Any, admin: Any, dispatcher: Any
) -> None:
    _, user, ws = member(admin)
    follow(admin, ws, user, "orders", "wa")
    rule(admin, ws, user, "orders", "wa", types=ORDERS)
    run = live(conn)
    obj = raw(conn, run)
    for s in (snap("27-01"), snap("27-01"), snap("27-01", status="rescinded")):
        orders.upsert(conn, WA, s, obj, run)
    conn.commit()
    assert rule_match.match_pending(dispatcher) == 2
    assert rule_match.match_pending(dispatcher) == 0
    [signed, status] = sent(admin)
    assert signed[0] == "Executive order 27-01: Flood recovery"
    assert signed[1] == f"Signed {TODAY:%b} {TODAY.day}, {TODAY.year} by Bob Ferguson"
    assert signed[2] == "/executive-orders/wa/27-01"
    assert status[1] == "Now rescinded, was in effect"


@pytest.mark.parametrize(
    ("signed", "kind"), [(TODAY - timedelta(days=90), "live"), (TODAY, "backfill")]
)
def test_an_old_order_and_a_backfill_are_not_news(
    conn: Any, admin: Any, signed: date, kind: str
) -> None:
    run = live(conn, kind)
    orders.upsert(conn, WA, snap("20-01", signed), raw(conn, run), run)
    conn.commit()
    assert _one(admin, "select count(*) from core.follow_events") == 0


def section(cite: str, body: str) -> Section:
    return Section(cite=cite, title="Hours", body=body, history=None, notes=None)


def code(conn: Any, run: int, *sections: Section, old: bool = False) -> None:
    statutes.record_statutes_batch(
        conn, WA, [(s, "https://example.test/law", None) for s in sections], run
    )
    if old:  # stored on an earlier day, so the next load keeps it as history
        conn.cursor().execute("update core.statutes set as_of = as_of - 30")
    conn.commit()


def nodes(admin: Any) -> None:
    cur = admin.cursor()
    for cite, level, parent, heading in (
        ("RCW 49", "title", None, "LABOR"),
        ("RCW 49.46", "chapter", "RCW 49", "MINIMUM WAGE"),
        ("RCW 49.46.010", "section", "RCW 49.46", "Definitions."),
        ("RCW 49.46.020", "section", "RCW 49.46", "Minimum hourly wage."),
    ):
        cur.execute(
            "insert into core.statute_nodes (jurisdiction_id, cite, level, parent_cite, sort_key,"
            " heading, source_url, official_url) values (%s, %s, %s, %s, %s, %s, 'x', 'x')",
            (WA, cite, level, parent, cite, heading),
        )
    cur.execute(
        "insert into core.statute_codes (abbr, jurisdiction_id, name, short, prefix, source,"
        " time_zone, home_url, slug_prefix) values ('wa', %s, 'Revised Code of Washington', 'RCW',"
        " 'RCW', 'wa-rcw', 'America/Los_Angeles', 'x', 'RCW') on conflict do nothing",
        (WA,),
    )


@pytest.mark.parametrize("target", ["RCW 49.46.020", "RCW 49.46", "RCW 49"])
def test_new_words_alert_followers_of_the_section_and_of_every_part_above_it(
    conn: Any, admin: Any, dispatcher: Any, target: str
) -> None:
    _, user, ws = member(admin)
    follow(admin, ws, user, "law", f"{WA}|{target}")
    rule(admin, ws, user, "law", f"{WA}|{target}", types=["law.changed"])
    run = live(conn)
    nodes(admin)
    first = [section("RCW 49.46.010", "Old words."), section("RCW 49.46.020", "Pay $15.")]
    code(conn, run, *first, old=True)
    assert _one(admin, "select count(*) from core.follow_events") == 0  # a first load is history
    new = [section("RCW 49.46.010", "New words."), section("RCW 49.46.020", "Pay $17.")]
    code(conn, run, *new)
    code(conn, run, *new)
    assert rule_match.match_pending(dispatcher) == 1  # one alert for the chapter, not two
    assert sent(admin) == [
        ("RCW 49.46: MINIMUM WAGE", "New text in RCW 49.46.010, RCW 49.46.020", "/law/wa/RCW-49.46")
    ]


def test_spacing_alone_is_not_news_and_another_chapter_is_not_told(
    conn: Any, admin: Any, dispatcher: Any
) -> None:
    _, user, ws = member(admin)
    follow(admin, ws, user, "law", f"{WA}|RCW 70.02")
    rule(admin, ws, user, "law", f"{WA}|RCW 70.02", types=["law.changed"])
    run = live(conn)
    nodes(admin)
    code(conn, run, section("RCW 49.46.020", "Pay $15."), old=True)
    code(conn, run, section("RCW 49.46.020", "Pay   $15."))
    assert _one(admin, "select count(*) from core.follow_events") == 0
    conn.cursor().execute("update core.statutes set as_of = as_of - 15")
    code(conn, run, section("RCW 49.46.020", "Pay $17."))
    assert _one(admin, "select count(*) from core.follow_events") == 1
    assert rule_match.match_pending(dispatcher) == 0


def test_a_repair_of_stored_text_is_not_news(conn: Any, admin: Any, dispatcher: Any) -> None:
    """K-1191: a reload that puts right text Kestrel cut writes the text and tells nobody."""
    nodes_run = live(conn)
    nodes(admin)
    code(conn, nodes_run, section("RCW 49.46.020", ""), old=True)
    code(conn, live(conn, "backfill"), section("RCW 49.46.020", "Pay $15."))
    newest = "select body from core.statutes order by as_of desc limit 1"
    assert _one(admin, newest) == "Pay $15."
    assert _one(admin, "select count(*) from core.follow_events") == 0


def test_a_part_opens_at_the_address_the_site_gives_it() -> None:
    # The same three cites are in apps/web/test/k1069-follow-orders-law.test.ts.
    assert rule_match.law_path("wa", "RCW", "RCW 49.46.020") == "/law/wa/RCW-49.46.020"
    assert rule_match.law_path("us", "US", "42 U.S.C. 1983") == "/law/us/42%20U.S.C.%201983"
    assert (
        rule_match.law_path("ca", "CA", "Cal. Bus. & Prof. Code § 1")
        == "/law/ca/CA-+Cal._Bus._~26_Prof._Code_~C2~A7_1"
    )
