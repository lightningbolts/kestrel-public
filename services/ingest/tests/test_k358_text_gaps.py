"""K-358 (decision 0429): bill text for the states stuck near zero.

* Connecticut: www.cga.ct.gov sends its leaf certificate without the Go Daddy G2 intermediate,
  so every fetch failed TLS verification and the listing run fetched nothing. The TLS context
  for the host carries the intermediate, which issued the recorded leaf, and a recorded
  Connecticut PDF named in the recorded FTP listing becomes the version's text through the
  listing run, with its fetch_text job done.
* Montana: its PDFs print a margin number on blank lines ('   3'), and the reader stopped at the
  first one, so each version stored a line or two. A recorded Montana version's fetch_text job
  now stores the whole text with its printed lines, and `text.reread` reads a stored payload
  again, with no request, replacing the cut-short text once and writing nothing the second time.
* The queueing command, `text.backfill --backlog --jurisdiction`, queues one fetch_text job per
  version with no text in that jurisdiction, at the version's tier, and nothing on a second run.

Every fixture was recorded once from the official source (tests/fixtures/k358_text/manifest.json);
no test calls the network.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import ssl
from pathlib import Path
from typing import Any

from fast.test_k248_bulk_text_db import seed
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.raw_store import LocalRawStore, object_key
from kestrel_ingest.pipeline.runs import finish_run, start_run
from kestrel_ingest.text import backfill, listings, pdf_lines, reread, tiers
from kestrel_ingest.text.fetch import SOURCE, fetch_text, publish_text, read_text
from kestrel_ingest.text.listings import STATES, key
from kestrel_ingest.tls import GODADDY_G2, INTERMEDIATES, context_for
from wa_wslws.conftest import conn, scratch_db, store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).resolve().parent / "fixtures"
K358 = FIXTURES / "k358_text"
LISTINGS = FIXTURES / "bulk_text"

CT = "ocd-jurisdiction/country:us/state:ct/government"
MT = "ocd-jurisdiction/country:us/state:mt/government"
CT_PDF = "2026HJ-00042-R01-HB.PDF"
CT_URL = f"ftp://ftp.cga.ct.gov/2026/tob/h/pdf/{CT_PDF}"
MT_PDF = "mt-HB0135_1.pdf"
MT_URL = "https://docs.legmt.gov/download-ticket?ticketId=5bfba226-63b7-4598-9bd0-00d8e614a219"
# The SHA-256 of the intermediate's DER bytes, as tls.py documents it.
GODADDY_G2_SHA256 = "973a41276ffd01e027a2aad49e34c37846d3e976ff6a620b6712e33832041aa6"


def _manifest() -> dict[str, dict[str, Any]]:
    m: dict[str, dict[str, Any]] = json.loads((K358 / "manifest.json").read_text())
    return m


def _rows(conn: Any, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:  # noqa: F811
    cur = conn.cursor()
    cur.execute(sql, params)
    rows = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return rows


def _text(conn: Any, url: str) -> str | None:  # noqa: F811
    rows = _rows(
        conn,
        "select v.text_object_key from core.bill_versions v where v.url = %s",
        (url,),
    )
    return None if rows[0][0] is None else str(rows[0][0])


def _events(conn: Any) -> int:  # noqa: F811
    return int(_rows(conn, "select count(*) from core.bill_events")[0][0])


# --- Connecticut ---------------------------------------------------------------------------------


def test_the_fixtures_were_recorded_from_the_official_hosts() -> None:
    m = _manifest()
    assert m[CT_PDF]["url"] == f"https://www.cga.ct.gov/2026/tob/h/pdf/{CT_PDF}"
    assert m[MT_PDF]["url"] == MT_URL
    for name, entry in m.items():
        assert hashlib.sha256((K358 / name).read_bytes()).hexdigest() == entry["sha256"]


def test_connecticut_hosts_verify_with_the_go_daddy_intermediate(tmp_path: Path) -> None:
    for host in ("www.cga.ct.gov", "cga.ct.gov"):
        assert INTERMEDIATES[host] == (GODADDY_G2,)
        ctx = context_for(host)
        assert ctx is not None and ctx.verify_mode == ssl.CERT_REQUIRED
        # The chain must still end at a system root (no partial chains).
        assert not ctx.verify_flags & getattr(ssl, "VERIFY_X509_PARTIAL_CHAIN", 0)
    der = ssl.PEM_cert_to_DER_cert(GODADDY_G2)
    assert hashlib.sha256(der).hexdigest() == GODADDY_G2_SHA256
    # The recorded leaf of www.cga.ct.gov names this intermediate as its issuer.
    inter = tmp_path / "inter.pem"
    inter.write_text(GODADDY_G2)
    leaf = ssl._ssl._test_decode_cert(str(K358 / "www.cga.ct.gov-leaf.pem"))  # type: ignore[attr-defined]
    issuer = ssl._ssl._test_decode_cert(str(inter))  # type: ignore[attr-defined]
    assert leaf["issuer"] == issuer["subject"]
    assert ("commonName", "*.cga.ct.gov") in [x for rdn in leaf["subject"] for x in rdn]
    assert ("commonName", "Go Daddy Root Certificate Authority - G2") in [
        x for rdn in issuer["issuer"] for x in rdn
    ]


class CtLister:
    """The recorded FTP listing of /2026/tob/h/pdf, by path."""

    def __init__(self) -> None:
        m = json.loads((LISTINGS / "manifest.json").read_text())
        name = next(n for n, e in m.items() if e["url"] == "ftp://ftp.cga.ct.gov/2026/tob/h/pdf")
        self.lines = gzip.decompress((LISTINGS / name).read_bytes()).decode().splitlines()
        self.asked: list[str] = []

    def dir_lines(self, url: str) -> list[str]:
        self.asked.append(url)
        return self.lines if url.rstrip("/").endswith("/2026/tob/h/pdf") else []


class CtSite:
    """www.cga.ct.gov with the recorded PDF; never the network."""

    def __init__(self) -> None:
        self.requests: list[str] = []

    def get(self, url: str) -> Response:
        self.requests.append(url)
        if key(url) == key(f"/2026/tob/h/pdf/{CT_PDF}"):
            return Response(url, 200, "application/pdf", (K358 / CT_PDF).read_bytes())
        return Response(url, 404, "text/html", b"not recorded")


def test_a_recorded_connecticut_pdf_becomes_the_version_text(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    ids = seed(
        conn, "ct", CT, ("2026", "2026-02-04", "2026-05-06"), [("HJ", 42, "ct-lower", CT_URL)]
    )
    vid = ids[CT_URL]
    assert _rows(
        conn, "select status from ingest.jobs where dedupe_key = %s", (f"fetch_text:{vid}",)
    ) == [("pending",)]
    events = _events(conn)
    site = CtSite()

    counts = listings.sync(conn, store, STATES["ct"], site, CtLister())

    assert counts.published == 1 and counts.failed == 0
    assert site.requests == [f"https://www.cga.ct.gov/2026/tob/h/pdf/{CT_PDF}"]
    text = store.get(str(_text(conn, CT_URL))).decode()
    assert "Claims Commissioner, file number 27178" in text
    assert "permission to sue the state" in text
    assert _rows(
        conn, "select status from ingest.jobs where dedupe_key = %s", (f"fetch_text:{vid}",)
    ) == [("done",)]
    lines = _rows(
        conn,
        "select cardinality(lines) from core.bill_version_line_maps where version_id = %s",
        (vid,),
    )
    assert lines == [(8,)]
    assert _events(conn) == events


# --- Montana -------------------------------------------------------------------------------------


def test_blank_numbered_lines_keep_the_count() -> None:
    page = "\n".join(
        [
            "69th Legislature 2025",
            "   1                 HOUSE BILL NO. 135",
            "   2",
            "   3      A BILL FOR AN ACT",
            "   4      ENTITLED.",
            "   5",
            "   6           Section 1. Text.",
        ]
    )
    got = pdf_lines._numbered_lines(page)
    assert [n for n, _, _ in got] == [1, 3, 4, 6]
    assert [t for _, _, t in got] == [
        "HOUSE BILL NO. 135",
        "A BILL FOR AN ACT",
        "ENTITLED.",
        "Section 1. Text.",
    ]
    # A blank line starts a paragraph; a line that follows one does not.
    assert [i for _, i, _ in got] == [True, True, False, True]


def test_a_lone_page_number_before_line_one_is_not_a_line() -> None:
    page = "\n".join(["   1", "   1   First line.", "   2   Second line.", "   3"])
    got = pdf_lines._numbered_lines(page)
    assert [(n, t) for n, _, t in got] == [(1, "First line."), (2, "Second line.")]
    # A page whose second page begins with a blank line 1.
    page2 = "\n".join(["- 2 -", "   1", "   2   NEW SECTION. Section 2."])
    assert [(n, t) for n, _, t in pdf_lines._numbered_lines(page2)] == [
        (2, "NEW SECTION. Section 2.")
    ]


def test_the_recorded_montana_pdf_reads_whole() -> None:
    text = read_text(MT_URL, (K358 / MT_PDF).read_bytes(), "application/pdf", "application/pdf")
    assert text.text.startswith("HOUSE BILL NO. 135")
    assert "may not be commenced more than 5 years" in text.text
    assert text.text.endswith("- END -")
    assert len(text.lines) == 28
    assert {ln.page for ln in text.lines} == {1, 2}


class MtSite:
    def __init__(self) -> None:
        self.requests: list[str] = []

    def get(self, url: str) -> Response:
        self.requests.append(url)
        assert url == MT_URL
        return Response(url, 200, "application/pdf", (K358 / MT_PDF).read_bytes())


def _mt(conn: Any) -> str:  # noqa: F811
    ids = seed(
        conn, "mt", MT, ("2025", "2025-01-06", "2025-05-02"), [("HB", 135, "mt-lower", MT_URL)]
    )
    return ids[MT_URL]


def test_a_recorded_montana_version_gets_its_whole_text(conn: Any, store: LocalRawStore) -> None:  # noqa: F811
    vid = _mt(conn)
    assert _rows(
        conn, "select count(*) from ingest.jobs where dedupe_key = %s", (f"fetch_text:{vid}",)
    ) == [(1,)]
    events = _events(conn)
    run_id = start_run(conn, SOURCE, MT, "live")
    site = MtSite()
    fetch_text(conn, store, site, run_id, vid)
    finish_run(conn, run_id, "succeeded", {}, [])
    assert site.requests == [MT_URL]
    text = store.get(str(_text(conn, MT_URL))).decode()
    assert "Codification instruction" in text and len(text) > 2000
    assert _events(conn) == events


def test_reread_replaces_a_cut_short_text_from_the_stored_pdf(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    vid = _mt(conn)
    body = (K358 / MT_PDF).read_bytes()
    payload = object_key(SOURCE, hashlib.sha256(body).digest())
    store.put(payload, body, "application/pdf")
    # What the reader stored before K-358: the first two printed lines.
    whole = read_text(MT_URL, body, "application/pdf")
    short = pdf_lines.BillText(
        whole.text[: whole.lines[1].char_end], whole.lines[:2], whole.page_count
    )
    bill = _rows(conn, "select bill_id::text from core.bill_versions where id = %s", (vid,))[0][0]
    publish_text(
        conn, store, bill_id=bill, version_id=vid, url=MT_URL, text=short, source_object_key=payload
    )
    assert (
        store.get(str(_text(conn, MT_URL))).decode()
        == "HOUSE BILL NO. 135\nINTRODUCED BY S. FITZPATRICK"
    )
    events = _events(conn)

    dry = reread.reread(conn, store, MT, dry_run=True)
    assert (dry.read, dry.replaced, dry.same, dry.failed) == (1, 1, 0, 0)
    assert store.get(str(_text(conn, MT_URL))).decode().startswith("HOUSE BILL NO. 135\nINTRODUCED")
    assert len(store.get(str(_text(conn, MT_URL))).decode()) < 100

    first = reread.reread(conn, store, MT)
    assert (first.read, first.replaced, first.same, first.failed) == (1, 1, 0, 0)
    assert store.get(str(_text(conn, MT_URL))).decode() == whole.text
    lines = _rows(
        conn,
        "select cardinality(lines) from core.bill_version_line_maps where version_id = %s",
        (vid,),
    )
    assert lines == [(28,)]

    second = reread.reread(conn, store, MT)
    assert (second.read, second.replaced, second.same) == (1, 0, 1)
    assert _events(conn) == events
    # Another jurisdiction's versions are not read.
    assert reread.reread(conn, store, CT).read == 0


# --- the queueing command ------------------------------------------------------------------------


def _close_jobs(conn: Any) -> None:  # noqa: F811
    _rows(
        conn,
        "update ingest.jobs set status = 'done', finished_at = now()"
        " where kind = 'fetch_text' returning id",
    )


def _open(conn: Any) -> list[tuple[Any, ...]]:  # noqa: F811
    return _rows(
        conn,
        "select payload ->> 'version_id', status from ingest.jobs"
        " where kind = 'fetch_text' and status in ('pending', 'running')",
    )


def test_backlog_for_one_jurisdiction_queues_each_version_once(conn: Any) -> None:  # noqa: F811
    mt_urls = [
        "https://docs.legmt.gov/download-ticket?ticketId=a",
        "https://docs.legmt.gov/download-ticket?ticketId=b",
    ]
    seed(
        conn,
        "mt",
        MT,
        ("2027", "2027-01-04", "2027-04-30"),
        [("HB", 1, "mt-lower", mt_urls[0]), ("HB", 2, "mt-lower", mt_urls[1])],
    )
    seed(conn, "ct", CT, ("2026", "2026-02-04", "2026-05-06"), [("HJ", 42, "ct-lower", CT_URL)])
    # The seed queues a job per version, as a live run would; close them, as a backfill run
    # leaves the versions with none open.
    _close_jobs(conn)

    due = backfill.backlog(conn, jurisdiction=MT)
    conn.commit()
    mt_ids = {
        str(r[0])
        for r in _rows(
            conn,
            "select v.id from core.bill_versions v join core.bills b on b.id = v.bill_id"
            " where b.jurisdiction_id = %s",
            (MT,),
        )
    }
    assert {v for v, _ in due} == mt_ids and len(due) == 2
    tier = _rows(
        conn,
        f"with cur as ({tiers.CURRENT_SESSIONS}) select distinct {tiers.TIER} from core.bills b"
        " where b.jurisdiction_id = %s",
        (MT,),
    )
    assert {p for _, p in due} == {tier[0][0]}
    assert backfill.queue_tiered(conn, due) == 2

    again = backfill.backlog(conn, jurisdiction=MT)
    conn.commit()
    assert again == [] and backfill.queue_tiered(conn, again) == 0
    jobs = _open(conn)
    assert sorted(v for v, _ in jobs) == sorted(mt_ids) and {s for _, s in jobs} == {"pending"}


def test_the_command_takes_a_jurisdiction_with_the_backlog(monkeypatch: Any, conn: Any) -> None:  # noqa: F811
    seed(
        conn,
        "mt",
        MT,
        ("2027", "2027-01-04", "2027-04-30"),
        [("HB", 1, "mt-lower", "https://docs.legmt.gov/download-ticket?ticketId=a")],
    )
    _close_jobs(conn)
    seen: list[Any] = []
    real = backfill.backlog

    def spy(c: Any, per_host: int = backfill.PER_HOST, **kw: Any) -> Any:
        seen.append(kw.get("jurisdiction"))
        return real(c, per_host, **kw)

    monkeypatch.setattr(backfill, "backlog", spy)
    monkeypatch.setattr(backfill, "connect", lambda _url: conn)
    monkeypatch.setattr(backfill, "_normalizer_url", lambda: "unused")
    monkeypatch.setattr(conn, "close", lambda: None)
    assert backfill.main(["--backlog", "--jurisdiction", "mt", "--dry-run"]) == 0
    assert seen == [MT]
    assert _open(conn) == []
