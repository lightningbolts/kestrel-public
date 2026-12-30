# ruff: noqa: F811
"""K-855: compare policy language across legislatures, including embedded acts."""

from typing import Any

from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.text import backfill, related
from test_k706_read_efficiency import _session
from text.test_k54_jobs import _add_bill, _related
from wa_wslws.conftest import conn, scratch_db, store  # noqa: F401

MA = """Be it enacted by the Senate and House of Representatives in General Court
assembled, and by the authority of the same, as follows:
SECTION 1. Chapter 2 of the General Laws is hereby amended by adding the following section:
"""
FLORA = MA + "Eelgrass shall be the official marine flora of the Commonwealth."
BROKER = MA + "Insurers must notify the broker before terminating coverage in Massachusetts."
SITES = (
    "school library daycare hospital clinic shelter college park playground camp nursery preschool"
)
MODEL = """Every licensed water supplier in the Commonwealth of Massachusetts shall publish
monthly measurements of lead concentrations collected at public schools. Parents may request
an independent sample from any drinking fountain used by students without paying a fee.
""" + " ".join(
    f"Each {site} shall test drinking water at every {site} entrance "
    f"and submit the {site} results annually."
    for site in SITES.split()
)
TWIN = """Be it enacted by the Legislature of the State of Oregon:
Sec. 49. """ + MODEL.replace("Commonwealth of Massachusetts", "State of Oregon")
SHORT = "Section 7. " + MODEL
CROPS = "apple plum pear cherry peach walnut apricot corn grape bean melon orange".split()
REGIONS = (
    "north south east west central coastal valley mountain lake river plains harbor forest".split()
)


def _embedded(regions: list[str]) -> str:
    return (
        TWIN
        + " "
        + " ".join(
            f"{crop} growers in the {region} district shall report the annual harvest of {crop} "
            f"to the {region} regional {crop} board."
            for region in regions
            for crop in CROPS
        )
    )


LONG = _embedded(REGIONS)
LONGER = _embedded([*REGIONS, "desert", "inland"])
COMMON = "This act applies to all counties and municipalities within the state."
DUCK = "The mottled duck is the state symbol. " + COMMON
FIRM = (
    "The ownership of law firms by persons without a license is prohibited. Each firm must file "
    "annual disclosures of all partners with the board of professional responsibility before "
    "renewing its registration each year. " + COMMON
)


def test_unrelated_bills_share_only_the_form() -> None:
    assert not related.shingles(FLORA) & related.shingles(BROKER)


def test_model_language_survives_different_clauses_and_citations() -> None:
    assert related.shingles(SHORT) == related.shingles(TWIN)
    assert related.shingles("RCW 12.34.567 " + MODEL) == related.shingles("§ 82-13(a) " + MODEL)


def test_embedded_act_is_a_candidate_below_jaccard_threshold() -> None:
    a, b = (related.signature(related.shingles(t)) for t in (SHORT, LONG))
    j = related.similarity(a, b)
    assert related.MIN_EMBEDDED_SAME / related.SIGNATURE_SIZE <= j < related.MIN_SIMILARITY
    sizes = [len(related.shingles(t)) for t in (SHORT, LONG)]
    assert min(sizes) > 100
    assert j == 20 / related.SIGNATURE_SIZE
    assert j * sum(sizes) / (1 + j) / min(sizes) >= related.MIN_CONTAINMENT
    assert set(related.bands(a)) & set(related.bands(b))


def test_containment_floors_isolate_generic_and_weak_matches() -> None:
    assert related.MIN_EMBEDDED_SAME == 20
    assert related.MIN_CONTAINMENT_SHINGLES == 100
    for left, right, same in [(DUCK, FIRM, 27), (SHORT, LONGER, 19)]:
        a, b = related.shingles(left), related.shingles(right)
        if left == DUCK:
            assert max(len(a), len(b)) < 100
        else:
            assert min(len(a), len(b)) > 100
        x, y = related.signature(a), related.signature(b)
        assert set(related.bands(x)) & set(related.bands(y))
        j = related.similarity(x, y)
        assert j == same / related.SIGNATURE_SIZE < related.MIN_SIMILARITY
        assert j * (len(a) + len(b)) / (1 + j) / min(len(a), len(b)) >= related.MIN_CONTAINMENT


def test_tiny_bills_do_not_match_and_recheck_removes_old_row(conn: Any, store: Any) -> None:
    ma, ore = (backfill.jurisdiction_id(code) for code in ("ma", "or"))
    for code in ("ma", "or"):
        ensure_state(conn, code)
    here = _session(conn, ma, "2026")
    duck = _add_bill(conn, store, ma, here, 1, DUCK)
    firm = _add_bill(conn, store, ore, _session(conn, ore, "2025"), 2, FIRM)
    related.related_bills(conn, store, duck)
    related.related_bills(conn, store, firm)
    assert _related(conn) == []

    conn.cursor().execute(
        "insert into core.related_bills (bill_id, related_bill_id, same_jurisdiction, rank,"
        " similarity, version_id, related_version_id, method)"
        " select x.bill_id, y.bill_id, false, 1, %s, x.version_id, y.version_id, x.minhash_version"
        " from core.bill_minhash x cross join core.bill_minhash y"
        " where x.bill_id = %s and y.bill_id = %s",
        (27 / related.SIGNATURE_SIZE, duck, firm),
    )
    assert related.related_bills(conn, store, duck, notify=False) == 1
    assert _related(conn) == []
    assert related.related_bills(conn, store, duck, notify=False) == 0

    # A tiny cross-state Jaccard match still qualifies.
    twin = _add_bill(conn, store, ma, here, 3, FIRM)
    related.related_bills(conn, store, twin)
    assert [row[:5] for row in _related(conn)] == [(twin, firm, False, 1, 1.0)]


def test_groups_containment_and_replay(conn: Any, store: Any) -> None:
    ma, ore = (backfill.jurisdiction_id(code) for code in ("ma", "or"))
    for code in ("ma", "or"):
        ensure_state(conn, code)
    here, there = _session(conn, ma, "2026"), _session(conn, ore, "2025")
    flora = _add_bill(conn, store, ma, here, 1, FLORA)
    broker = _add_bill(conn, store, ma, here, 2, BROKER)
    model = _add_bill(conn, store, ma, here, 3, SHORT)
    twin = _add_bill(conn, store, ore, there, 4, TWIN)
    long = _add_bill(conn, store, ore, there, 5, LONG)
    domestic = _add_bill(conn, store, ma, here, 6, LONG)
    longer = _add_bill(conn, store, ore, there, 7, LONGER)
    for bill in (flora, broker, twin, long, domestic, longer, model):
        related.related_bills(conn, store, bill)
    rows = _related(conn)
    assert all(flora not in r[:2] and broker not in r[:2] for r in rows)
    own = [r for r in rows if r[0] == model]
    assert [r[1:4] for r in own] == [(twin, False, 1), (long, False, 2)]
    assert 0 < own[1][4] < related.MIN_SIMILARITY
    assert related.related_bills(conn, store, model) == 0
    assert related.related_bills(conn, store, model, notify=False) == 0
    assert _related(conn) == rows
    assert backfill.due_extras(conn, "related", None, None) == []
    cur = conn.cursor()
    cur.execute("select count(*) from core.bill_relations where kind = 'prior_session'")
    assert cur.fetchone()[0] == 0


def test_congress_and_structural_text() -> None:
    clause = """Be it enacted by the Senate and House of Representatives of the United
    States of America in Congress assembled, That """
    assert related.shingles(clause + SHORT) == related.shingles(SHORT)
    assert not related.shingles(MA)
    assert not related.shingles("Section 3. Chapter 50 of the General Laws.")


def test_stale_links_removed_even_when_only_the_form_remains(conn: Any, store: Any) -> None:
    ma = backfill.jurisdiction_id("ma")
    ensure_state(conn, "ma")
    session = _session(conn, ma, "2026")
    a = _add_bill(conn, store, ma, session, 1, MA)
    b = _add_bill(conn, store, ma, session, 2, BROKER)
    cur = conn.cursor()
    cur.execute(
        "insert into core.bill_minhash (bill_id, version_id, minhash_version, shingles,"
        " signature, bands) select bill_id, id, 'k54-minhash-v1', 25, array[1], array[2]"
        " from core.bill_versions"
    )
    cur.execute(
        "insert into core.related_bills (bill_id, related_bill_id, same_jurisdiction, rank,"
        " similarity, version_id, related_version_id, method)"
        " select x.bill_id, y.bill_id, true, 1, 0.31, x.id, y.id, 'k54-minhash-v1'"
        " from core.bill_versions x join core.bill_versions y on x.bill_id <> y.bill_id"
    )
    assert set(backfill.due_extras(conn, "related", None, None)) == {a, b}
    assert related.related_bills(conn, store, a) == 2
    assert _related(conn) == []
    assert backfill.due_extras(conn, "related", None, 1) == [b]
    assert related.related_bills(conn, store, a) == 0


def test_related_backfill_batches_at_history_priority() -> None:
    from unittest.mock import MagicMock

    db = MagicMock()
    cur = db.cursor.return_value
    cur.execute.side_effect = lambda sql, args: setattr(cur, "rowcount", len(args[-1]))
    ids = [str(i) for i in range(backfill.BATCH + 1)]
    assert backfill.queue_extras(db, "related", ids) == len(ids)
    assert db.commit.call_count == 2
    assert [call.args[1] for call in cur.execute.call_args_list] == [
        ("related_bills", True, "related_bills:", "", 9, batch) for batch in (ids[:-1], ids[-1:])
    ]
