"""K-130 Minnesota bill actions against a scratch database (decision 0239).

Fixtures: tests/fixtures/mn_revisor, recorded once from the real sources (rule 14). The day
played is Thursday, May 14, 2026. Each bill is first served as it stood before that day: the
recorded XML with its actions and versions from May 14 on taken out (`before`). A bill whose
first action is on or after May 14 did not exist yet and answers as the recorded missing bill
does. The journal indexes are served as they stood that night: the recorded pages with the
links to later days taken out. No test calls a live source.

Checked here: the first run is a silent backfill that adopts the bills Open States wrote
without a second copy of any action; the House and Senate journals of May 14 bring exactly the
day's actions, new bills and stage changes as events; the same payloads again write nothing;
and out of session the runner reads once a day.
"""

from __future__ import annotations

import gzip
import json
import re
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.adapters.mn_legislature import actions
from kestrel_ingest.adapters.mn_legislature.actions import run_live
from kestrel_ingest.adapters.mn_legislature.parse import JOURNAL_LIST_URL, parse_journal_list
from kestrel_ingest.adapters.mn_legislature.revisor import (
    API,
    HOUSE_JOURNALS_URL,
    MN,
    SOURCE,
    TZ,
    parse_bill,
    parse_house_journals,
    revisor_session,
)
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import finish_run, load_cursor, start_run

from fast.kit import (
    Recorded,
    ReplayHttp,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
    run_events,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "mn_revisor"
DAY = date(2026, 5, 14)
MORNING = datetime(2026, 5, 14, 14, 0, tzinfo=UTC)  # 9 AM Central: the backfill starts
NIGHT = datetime(2026, 5, 15, 4, 0, tzinfo=UTC)  # 11 PM Central: both journals are posted
REGULAR = revisor_session("2025-2026")
assert REGULAR is not None


def fixture(name: str) -> bytes:
    return gzip.decompress((FIXTURES / name).read_bytes())


MANIFEST: dict[str, Any] = json.loads((FIXTURES / "manifest.json").read_text())["files"]
BILLS = {
    name: (meta["url"], fixture(name))
    for name, meta in MANIFEST.items()
    if name.startswith("bills/2025-2026/")
}


# --- the day as it stood ---------------------------------------------------------------------


def _day_of(action: ET.Element) -> date | None:
    raw = (action.findtext("ACTION_DATE") or "").strip()
    if raw:
        return date.fromisoformat(raw[:10])
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})", action.findtext("ACTION_DESCRIPTION") or "")
    if m is None:
        return None
    year = int(m[3]) + (2000 if len(m[3]) == 2 else 0)
    return date(year, int(m[1]), int(m[2]))


def before(body: bytes, day: date) -> bytes | None:
    """The bill's XML as it stood before `day`: actions and versions from then on taken out,
    and its chapter number while it had no Secretary of State action. None when the bill had
    no action before `day`."""
    root = ET.fromstring(body)
    kept = 0
    listed = root.find("ACTIONS")
    for chamber in list(listed) if listed is not None else []:
        for el in list(chamber):
            on = _day_of(el)
            if on is not None and on >= day:
                chamber.remove(el)
            elif on is not None:
                kept += 1
    if kept == 0:
        return None
    versions = root.find("TEXT_VERSION_LIST")
    for el in list(versions if versions is not None else []):
        if (el.findtext("DATE_INSERT") or "")[:10] >= day.isoformat():
            versions.remove(el)  # type: ignore[union-attr]
    filed = any(
        (el.findtext("ACTION_TEXT") or "").startswith("Secretary of State")
        for el in root.iter("ACTION")
    )
    if not filed:
        for tag in ("LAW_TYPE", "LAW_NUMBER"):
            el = root.find(tag)
            if el is not None:
                el.text = ""
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def cut_house_index(page: bytes, day: date) -> bytes:
    """The House journal index without the links to journals after `day`."""
    text = page.decode("utf-8")
    for j in parse_house_journals(page):
        if j.day > day:
            text = text.replace(f"{j.stem}.htm", f"{j.stem}.gone")
    return text.encode()


def cut_senate_list(page: bytes, day: date) -> bytes:
    """The Senate journal list without the links to journals after `day`."""
    text = page.decode("utf-8")
    for j in parse_journal_list(page):
        if j.day > day:
            text = text.replace(f"{j.stem}.pdf", f"{j.stem}.gone")
    return text.encode()


@dataclass
class Revisor(ReplayHttp):
    """Recorded responses, and the recorded missing-bill page for any other bill."""

    def get(
        self, url: str, *, etag: str | None = None, last_modified: str | None = None
    ) -> Response:
        if url.startswith(API) and url not in self.routes:
            self.urls.append(url)
            return Response(url, 500, "text/html", fixture("missing.html.gz"))
        return super().get(url, etag=etag, last_modified=last_modified)


def journal_routes(day: date) -> dict[str, Recorded]:
    return {
        HOUSE_JOURNALS_URL: Recorded(
            cut_house_index(fixture("house/journals.html.gz"), day), "text/html", etag=f'"h{day}"'
        ),
        JOURNAL_LIST_URL: Recorded(
            cut_senate_list(fixture("senate/journal-list.html.gz"), day),
            "text/html",
            etag=f'"s{day}"',
        ),
        MANIFEST["house/J0514075.htm.gz"]["url"]: Recorded(
            fixture("house/J0514075.htm.gz"), "text/html", etag='"j1"'
        ),
        MANIFEST["senate/20260514075.pdf.gz"]["url"]: Recorded(
            fixture("senate/20260514075.pdf.gz"), "application/pdf", etag='"p1"'
        ),
    }


def morning() -> Revisor:
    routes = journal_routes(DAY - timedelta(days=1))
    for url, body in BILLS.values():
        old = before(body, DAY)
        if old is not None:
            routes[url] = Recorded(old, "text/xml")
    return Revisor(routes)


def night() -> Revisor:
    routes = journal_routes(DAY)
    for url, body in BILLS.values():
        routes[url] = Recorded(body, "text/xml")
    return Revisor(routes)


# --- the database ----------------------------------------------------------------------------


def seed(conn: Any, *, end: str = "2026-05-18") -> None:
    """Minnesota, its 2025-2026 session, and the bills Open States wrote before May 14 (the
    Revisor's own text, which is what the Open States scraper reads)."""
    ensure_state(conn, "mn")
    cur = conn.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2025-2026', '2025-2026 Regular Session', 'regular',"
        " true, '2025-01-14', %s)",
        (MN, end),
    )
    conn.commit()
    run_id = start_run(conn, "openstates", MN, "backfill")
    for _, body in BILLS.values():
        old = before(body, DAY)
        if old is None:
            continue
        snap = parse_bill(old, REGULAR).model_copy(
            update={
                "source": "openstates",
                "source_key": f"ocd-bill/{snap_key(old)}",
                "versions": (),
            }
        )
        commit_snapshot(
            conn, snap, run_id=run_id, run_kind="backfill", raw_object_id=None, timezone=TZ
        )
    finish_run(conn, run_id, "succeeded", {}, [])


def snap_key(body: bytes) -> str:
    root = ET.fromstring(body)
    return f"{root.findtext('FILE_TYPE')}{root.findtext('FILE_NUMBER')}"


def backfill(conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(actions, "MISS_RUN", 2)
    seed(conn)
    conn.held_actions = count(conn, "select count(*) from core.bill_actions")
    return run_live(conn, morning(), store, now=MORNING)


def test_the_first_run_is_a_silent_backfill(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = backfill(conn, store, monkeypatch)
    held = conn.held_actions
    assert_silent_backfill(conn, result)
    assert result is not None
    # Every bill Open States wrote is adopted, and no action is stored twice: the two
    # sources' descriptions hash alike.
    adopted = count(
        conn, "select count(distinct bill_id) from core.bill_source_ids where source = %s", SOURCE
    )
    assert adopted == count(conn, "select count(*) from core.bills") > 40
    assert count(conn, "select count(*) from core.bill_actions") == held
    assert count(conn, "select count(*) from core.bill_events") == 0
    # The backfill probed past the highest numbers and found nothing.
    state = load_cursor(conn, SOURCE, MN).value
    assert state["backfill"]["2025-2026"]["done"] is True
    # Journals before its first day are history; May 14's are not listed yet.
    seen = state["journals"]
    assert seen and all("read" in v for v in seen.values())
    assert not any(v["day"] >= DAY.isoformat() for v in seen.values())


def expected_events() -> Counter[tuple[str, str]]:
    """What May 14's journals bring, from the recorded files alone: each action and version
    the earlier copy lacks, and each bill that did not exist."""
    want: Counter[tuple[str, str]] = Counter()
    for _, body in BILLS.values():
        new = parse_bill(body, REGULAR)
        name = f"{new.bill_type} {new.base_number}"
        old_body = before(body, DAY)
        old = parse_bill(old_body, REGULAR) if old_body else None
        if old is None:
            want[(name, "bill.introduced")] += 1
        old_actions = Counter(
            (a.acted_on, a.chamber_id, a.description) for a in (old.actions if old else ())
        )
        for a in new.actions:
            key = (a.acted_on, a.chamber_id, a.description)
            if old_actions[key]:
                old_actions[key] -= 1
            else:
                want[(name, "action.added")] += 1
        old_versions = {v.source_version_key for v in (old.versions if old else ())}
        for v in new.versions:
            if v.source_version_key not in old_versions:
                want[(name, "version.added")] += 1
    return want


def test_the_days_journals_bring_the_days_actions(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    backfill(conn, store, monkeypatch)
    site = night()
    result = run_live(conn, site, store, now=NIGHT)
    assert result is not None and result.status == "succeeded", result and result.errors
    assert result.counts["journals_read"] == 2
    events = Counter(run_events(conn, result.run_id))
    want = expected_events() + OTHER_EVENTS
    assert events == want
    assert_changes(conn, result, sorted(want.elements()))
    # HF 5202 is named in a journal and not served: counted, not an error.
    assert result.counts["missing"] >= 1
    # The House journal names HF 3521; the governor signed it on May 12 (posted May 14).
    cur = conn.cursor()
    cur.execute(
        "select stage, last_action_on from core.bills where bill_type = 'HF' and base_number = 3521"
    )
    assert tuple(cur.fetchone()) == ("enacted", date(2026, 8, 1))
    conn.commit()


# The day's stage changes, enactments, and the sponsors of the bills introduced that day, each
# checked by hand against the recorded XML: HF 2433 passed the Senate on May 16 (passed_both),
# went to the governor on May 20 and was signed May 27; HF 4384 passed the House on May 16 and
# reached the Senate on May 17; HF 5149, introduced May 14, lists 35 authors.
OTHER_EVENTS: Counter[tuple[str, str]] = Counter(
    {
        ("HF 2433", "bill.enacted"): 1,
        ("HF 2433", "stage.changed"): 3,
        ("HF 3067", "bill.enacted"): 1,
        ("HF 3067", "stage.changed"): 3,
        ("HF 3426", "bill.enacted"): 1,
        ("HF 3426", "stage.changed"): 2,
        ("HF 4074", "bill.enacted"): 1,
        ("HF 4074", "stage.changed"): 3,
        ("HF 4138", "bill.enacted"): 1,
        ("HF 4138", "stage.changed"): 3,
        ("HF 4239", "bill.enacted"): 1,
        ("HF 4239", "stage.changed"): 2,
        ("HF 4240", "bill.enacted"): 1,
        ("HF 4240", "stage.changed"): 2,
        ("HF 4384", "stage.changed"): 2,
        ("HF 5074", "bill.enacted"): 1,
        ("HF 5074", "stage.changed"): 3,
        ("HF 5144", "sponsor.changed"): 1,
        ("HF 5144", "stage.changed"): 1,
        ("HF 5145", "sponsor.changed"): 1,
        ("HF 5145", "stage.changed"): 1,
        ("HF 5146", "sponsor.changed"): 1,
        ("HF 5146", "stage.changed"): 1,
        ("HF 5147", "sponsor.changed"): 1,
        ("HF 5147", "stage.changed"): 1,
        ("HF 5148", "sponsor.changed"): 7,
        ("HF 5148", "stage.changed"): 1,
        ("HF 5149", "sponsor.changed"): 35,
        ("HF 5149", "stage.changed"): 1,
        ("SF 1943", "stage.changed"): 1,
        ("SF 2373", "stage.changed"): 1,
        ("SF 3720", "bill.enacted"): 1,
        ("SF 3720", "stage.changed"): 3,
        ("SF 3891", "bill.enacted"): 1,
        ("SF 3891", "stage.changed"): 3,
        ("SF 4282", "bill.enacted"): 1,
        ("SF 4282", "stage.changed"): 2,
        ("SF 4339", "bill.enacted"): 1,
        ("SF 4339", "stage.changed"): 3,
        ("SF 4515", "stage.changed"): 2,
        ("SF 5073", "stage.changed"): 1,
        ("SF 5291", "sponsor.changed"): 1,
        ("SF 5291", "stage.changed"): 1,
        ("SF 5292", "sponsor.changed"): 1,
        ("SF 5292", "stage.changed"): 1,
        ("SF 5293", "sponsor.changed"): 1,
        ("SF 5293", "stage.changed"): 1,
        ("SF 5294", "sponsor.changed"): 5,
        ("SF 5294", "stage.changed"): 1,
    }
)


def test_the_same_payloads_again_write_nothing(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    backfill(conn, store, monkeypatch)
    site = night()
    run_live(conn, site, store, now=NIGHT)
    site.urls.clear()
    later = run_live(conn, site, store, now=NIGHT + timedelta(minutes=31))
    assert_idempotent(conn, later)
    assert later is not None
    # The journals answered 304 and the bills read again were unchanged.
    assert later.counts["journals_read"] == 0
    assert later.counts["pending_read"] > 0 and later.counts["changed"] == 0
    raw_before = count(conn, "select count(*) from ingest.raw_objects")
    again = run_live(conn, site, store, now=NIGHT + timedelta(minutes=62))
    assert_idempotent(conn, again)
    assert count(conn, "select count(*) from ingest.raw_objects") == raw_before


def test_out_of_session_it_reads_once_a_day(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(actions, "MISS_RUN", 2)
    seed(conn, end="2026-05-13")
    first = run_live(conn, morning(), store, now=MORNING)
    assert_silent_backfill(conn, first)
    site = morning()
    # Inside the idle pace the next start writes nothing.
    assert run_live(conn, site, store, now=MORNING + timedelta(minutes=2)) is None
    assert site.urls == []
    later = run_live(conn, site, store, now=MORNING + timedelta(hours=26))
    assert later is not None and later.status == "succeeded", later and later.errors
    # Out of session, the daily run's rotation reads every known bill.
    assert later.counts["unchanged"] == count(conn, "select count(*) from core.bills")
    assert run_events(conn, later.run_id) == []


def test_no_minnesota_session_in_core_means_no_run(conn: Any, store: LocalRawStore) -> None:
    ensure_state(conn, "mn")
    conn.commit()
    site = night()
    assert run_live(conn, site, store, now=NIGHT) is None
    assert site.urls == []
