"""K-762 batch 6 (decision 0726): the Alabama, Massachusetts roll call, North Dakota,
Connecticut and Georgia pollers.

Every probe is driven by a fake fetcher and hand-built or recorded answers, never a live call
(rule 14). For each runner the checks are the brief's:

* an unchanged source makes the probe return False (a 304, the same ids and dates, the same FTP
  listing lines, or the same roll call ids);
* a changed source returns True;
* the probe sends the validators it holds on its second call (ND's If-Modified-Since, MA's ETag);
* the old one-run path (`main([])`) is unchanged, and the probe is wired to it;
* for Georgia, no token or key can reach a probe's error.

The recorded fixtures are under `tests/fixtures/{al_alison,ma_malegislature,nd_legis}`; the CT
listing and the Georgia vote lists are hand-built where a recorded listing is not kept.
"""

from __future__ import annotations

import gzip
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.adapters.al_alison import live as al_live
from kestrel_ingest.adapters.al_alison import queries as q
from kestrel_ingest.adapters.al_alison import rest
from kestrel_ingest.adapters.ct_cga import live as ct_live
from kestrel_ingest.adapters.ct_cga.parse import HOST as CT_HOST
from kestrel_ingest.adapters.ct_cga.parse import listing_url as ct_listing_url
from kestrel_ingest.adapters.ga_legis import live as ga_live
from kestrel_ingest.adapters.ma_malegislature import live as ma_live
from kestrel_ingest.adapters.ma_malegislature.parse import house_pdf_url, senate_list_url
from kestrel_ingest.adapters.nd_legis import live as nd_live
from kestrel_ingest.adapters.nd_legis import parse as nd_parse
from kestrel_ingest.fast import live as fast
from kestrel_ingest.http import Response

from fast.ga_fake import SESSION_ID, FakeGeorgia
from fast.kit import Recorded, ReplayHttp

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
NOW = datetime(2026, 12, 11, 16, 0, tzinfo=UTC)


def body(*parts: str) -> bytes:
    path = FIXTURES.joinpath(*parts)
    return gzip.decompress(path.read_bytes()) if path.suffix == ".gz" else path.read_bytes()


class Recording(ReplayHttp):
    """A replay client that records the validators every conditional GET sent."""

    def __init__(self, routes: dict[str, Recorded]) -> None:
        super().__init__(routes)
        self.sent: list[tuple[str, str | None, str | None]] = []

    def get(
        self,
        url: str,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
        **kw: Any,
    ) -> Any:
        self.sent.append((url, etag, last_modified))
        return super().get(url, etag=etag, last_modified=last_modified, **kw)


def second_sent(client: Recording, url: str) -> tuple[str | None, str | None]:
    calls = [one for one in client.sent if one[0] == url]
    assert len(calls) >= 2, calls
    return calls[1][1], calls[1][2]


# --- Alabama: the change-list probe and the REST meetings and agendas ----------------------------


def history(day: str, matter: str, **extra: Any) -> dict[str, Any]:
    """One history row as the change list gives it."""
    return {
        "calendarDate": day,
        "body": "House",
        "matter": matter,
        "amdSub": None,
        "amdSubFileUrl": None,
        "committee": None,
        "voteType": None,
        "rollCallNbr": None,
        "voteSummary": None,
        **extra,
    }


def bill(id: str, number: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {"id": id, "instrumentNbr": number, "history": rows}


def changes(rows: list[dict[str, Any]], *, count: int | None = None, new_bills: int = 0) -> bytes:
    """The trimmed `alChanges` answer the probe reads: the first page of changed bills with
    their history, and the new-bill count."""
    return json.dumps(
        {
            "data": {
                "changed": {"data": rows, "count": len(rows) if count is None else count},
                "newBills": {"count": new_bills},
            }
        }
    ).encode()


class AlisonClient:
    """ALISON's GraphQL GET and REST GETs, with conditional answers for the REST lists."""

    def __init__(self, items: bytes, meetings: Recorded, agendas: Recorded) -> None:
        self.items = items
        self.lists = {rest.url(rest.MEETINGS_PATH): meetings, rest.url(rest.AGENDAS_PATH): agendas}
        self.sent: list[tuple[str, str | None, str | None, dict[str, str] | None]] = []

    def get(
        self,
        url: str,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
        headers: dict[str, str] | None = None,
        **_: Any,
    ) -> Response:
        self.sent.append((url, etag, last_modified, headers))
        if url.startswith(q.URL):
            return Response(url, 200, "application/json", self.items)
        recorded = self.lists[url]
        if (etag and recorded.etag == etag) or (
            last_modified and recorded.last_modified == last_modified
        ):
            return Response(url, 304, None, b"", recorded.etag, recorded.last_modified)
        return Response(
            url,
            recorded.status,
            recorded.media_type,
            recorded.body,
            recorded.etag,
            recorded.last_modified,
        )


def alabama_client(items: bytes | None = None) -> AlisonClient:
    meetings = Recorded(
        json.dumps([{"id": 1, "linxId": 10, "startDate": "2026-05-05T10:00:00"}]).encode(),
        "application/json",
        etag='"m"',
    )
    agendas = Recorded(json.dumps([]).encode(), "application/json", etag='"a"')
    if items is None:
        items = changes([bill("1", "HB1", [history("2026-05-11", "Filed")])])
    return AlisonClient(items, meetings, agendas)


WINDOW = {"2026SS1": ("2026-05-10", "0")}


def test_the_alabama_probe_compares_changed_bills_not_bytes() -> None:
    client = alabama_client()
    probe = al_live.ChangesProbe()
    probe.note(WINDOW)
    assert probe(client) is False  # the start run just read the lists: a baseline
    assert probe(client) is False  # the REST lists answer 304; the changed bills are the same
    assert second_sent_al(client, rest.url(rest.MEETINGS_PATH)) == ('"m"', None)
    assert all(headers == q.HEADERS for url, _, _, headers in client.sent if url.startswith(q.URL))

    # The same changed bills with an extra field are not a change.
    client.items = changes([bill("1", "HB1", [history("2026-05-11", "Filed", extra=1)])])
    assert probe(client) is False

    # A moved history row is a change.
    client.items = changes([bill("1", "HB1", [history("2026-05-12", "Filed")])])
    assert probe(client) is True
    assert probe(client) is False

    # A new meeting id is a change too.
    client.lists[rest.url(rest.MEETINGS_PATH)] = Recorded(
        json.dumps([{"id": 2, "linxId": 11, "startDate": "2026-05-06T10:00:00"}]).encode(),
        "application/json",
        etag='"m2"',
    )
    assert probe(client) is True


def test_the_alabama_probe_sees_a_new_history_row_on_a_bill_dated_today() -> None:
    client = alabama_client(changes([bill("7", "HB7", [history("2026-05-11", "Filed")])]))
    probe = al_live.ChangesProbe()
    probe.note(WINDOW)
    assert probe(client) is False

    # A second action today on the same bill: its id and last action date are unchanged.
    client.items = changes(
        [
            bill(
                "7",
                "HB7",
                [history("2026-05-11", "Filed"), history("2026-05-11", "Referred to Rules")],
            )
        ]
    )
    assert probe(client) is True
    assert probe(client) is False


def test_the_alabama_probe_sees_a_new_bill_above_max_id() -> None:
    client = alabama_client(changes([]))
    probe = al_live.ChangesProbe()
    probe.note({"2026SS1": ("2026-05-10", "5")})
    assert probe(client) is False

    # A new bill with no action yet is invisible to the change list's rows; its count is not.
    client.items = changes([], new_bills=1)
    assert probe(client) is True
    assert probe(client) is False


def test_the_alabama_probe_ignores_a_tie_reordered_answer() -> None:
    first = bill("1", "HB1", [history("2026-05-11", "Filed"), history("2026-05-10", "Prefiled")])
    charged = bill("2", "HB2", [history("2026-05-11", "Reported")])
    client = alabama_client(changes([first, charged]))
    probe = al_live.ChangesProbe()
    probe.note(WINDOW)
    assert probe(client) is False

    # The server returns the bills tied on today's date, and each bill's history, in another
    # order: nothing changed.
    client.items = changes(
        [
            bill("2", "HB2", [history("2026-05-11", "Reported")]),
            bill("1", "HB1", [history("2026-05-10", "Prefiled"), history("2026-05-11", "Filed")]),
        ]
    )
    assert probe(client) is False


def second_sent_al(client: AlisonClient, url: str) -> tuple[str | None, str | None]:
    calls = [one for one in client.sent if one[0] == url]
    assert len(calls) >= 2, calls
    return calls[1][1], calls[1][2]


# --- Massachusetts: the Senate id list and the next House PDF -------------------------------------


def test_the_massachusetts_probe_watches_senate_ids_and_the_next_house_pdf() -> None:
    court = 194
    senate = body("ma_malegislature", "194", "senate-list.json.gz")
    next_pdf = house_pdf_url(court, 276)
    routes = {
        senate_list_url(court): Recorded(senate, "application/json", etag='"s"'),
        next_pdf: Recorded(b"", "application/pdf", status=404),
    }
    client = Recording(routes)
    probe = ma_live.VotesProbe()
    probe.note({court: 276})
    assert probe(client) is False  # baseline: the list is read and the PDF is missing
    assert probe(client) is False  # the list answers 304 and the PDF is still missing
    assert second_sent(client, senate_list_url(court)) == ('"s"', None)

    # The next House number is posted.
    routes[next_pdf] = Recorded(b"%PDF", "application/pdf")
    assert probe(client) is True
    assert probe(client) is False  # reported once

    # The run read it and moved on: a new number's first sight is the baseline.
    probe.note({court: 277})
    routes[house_pdf_url(court, 277)] = Recorded(b"", status=404)
    assert probe(client) is False

    # A new Senate roll call id is a change.
    ids = json.loads(senate)
    ids.append({"RollCallNumber": 999})
    routes[senate_list_url(court)] = Recorded(json.dumps(ids).encode(), etag='"s2"')
    assert probe(client) is True


# --- North Dakota: If-Modified-Since and a SHA of the bytes ---------------------------------------


def test_the_north_dakota_probe_uses_if_modified_since_and_a_sha() -> None:
    headers = json.loads((FIXTURES / "nd_legis" / "headers.json").read_text())
    bills_url = nd_parse.assembly_url("69-2025", "bills")
    roll_url = nd_parse.assembly_url("69-2025", "roll_call")
    routes = {
        nd_parse.ASSEMBLIES_URL: Recorded(
            body("nd_legis", "assemblies.json.gz"),
            last_modified=headers["assemblies"]["last_modified"],
        ),
        bills_url: Recorded(
            body("nd_legis", "bills.json.gz"), last_modified=headers["bills"]["last_modified"]
        ),
        roll_url: Recorded(
            body("nd_legis", "roll_call.json.gz"),
            last_modified=headers["roll_call"]["last_modified"],
        ),
    }
    client = Recording(routes)
    probe = nd_live.FilesProbe(now=lambda: NOW)
    probe.note("69-2025")
    assert probe(client) is False  # baseline
    assert probe(client) is False  # three 304s
    assert second_sent(client, bills_url) == (None, headers["bills"]["last_modified"])

    # The mtime moved but the bytes did not: not a change.
    routes[bills_url] = Recorded(
        body("nd_legis", "bills.json.gz"), last_modified="Thu, 10 Dec 2026 00:00:00 GMT"
    )
    assert probe(client) is False

    # The bytes changed: a change.
    routes[bills_url] = Recorded(
        body("nd_legis", "bills.json.gz") + b"\n",
        last_modified="Fri, 11 Dec 2026 00:00:00 GMT",
    )
    assert probe(client) is True


# --- Connecticut: the two vote folders' FTP listings ----------------------------------------------


class ListingSession:
    def __init__(self, lines: dict[str, list[str]]) -> None:
        self.lines = lines

    def dir_lines(self, url: str) -> list[str]:
        return list(self.lines.get(url, []))

    def close(self) -> None:
        return None


class ListingFtp:
    def __init__(self, lines: dict[str, list[str]]) -> None:
        self.lines = lines
        self.opened: list[str] = []

    def open(self, host: str) -> ListingSession:
        self.opened.append(host)
        return ListingSession(self.lines)


def test_the_connecticut_probe_compares_the_vote_folder_listings() -> None:
    house = ct_listing_url(2026, "vote-h")
    senate = ct_listing_url(2026, "vote-s")
    ftp = ListingFtp(
        {
            house: [
                "-rw-r--r-- 1 ftp ftp 0 May 05 18:00 2026HV-00001-R00SB00083-HV.PDF",
            ],
            senate: [],
        }
    )
    probe = ct_live.VotesProbe(ftp)
    probe.note(2026)
    assert probe(None) is False  # baseline
    assert probe(None) is False  # the same lines
    assert ftp.opened == [CT_HOST, CT_HOST]

    # A file is posted to the House folder: a change.
    ftp.lines[house].append("-rw-r--r-- 1 ftp ftp 0 May 05 18:05 2026HV-00002-R00SB00083-HV.PDF")
    assert probe(None) is True
    assert probe(None) is False

    # A folder that was missing and now lists a file is a change too.
    missing = ct_listing_url(2026, "vote-s")
    ftp.lines[missing] = ["-rw-r--r-- 1 ftp ftp 0 May 05 18:10 2026SV-00001-R00SB00083-SV.PDF"]
    assert probe(None) is True

    # The run moves to a new session year: its first sight is the baseline.
    probe.note(2027)
    ftp.lines[ct_listing_url(2027, "vote-h")] = ["-rw-r--r-- 1 ftp ftp 0 Jan 05 12:00 a.PDF"]
    assert probe(None) is False


# --- Georgia: the vote lists, with the token kept across probes ----------------------------------


def test_the_georgia_probe_compares_vote_ids_and_keeps_one_token() -> None:
    fake = FakeGeorgia()
    probe = ga_live.VotesProbe()
    probe.note([(SESSION_ID, "20252026")])
    assert probe(fake) is False  # baseline
    assert fake.tokens == 1
    assert probe(fake) is False  # the same ids, the same token
    assert fake.tokens == 1

    fake.without_votes(26644)  # a roll call leaves the House list
    assert probe(fake) is True
    assert fake.tokens == 1


def test_a_georgia_probe_error_carries_no_token() -> None:
    class Refusing(FakeGeorgia):
        def get(self, url: str, *, headers: dict[str, str] | None = None, **_: Any) -> Response:
            if "authentication/token" in url:
                return Response(url, 200, "application/json", b'"SECRET-TOKEN"')
            return Response(url, 500, None, b"")

    probe = ga_live.VotesProbe()
    probe.note([(SESSION_ID, "20252026")])
    with pytest.raises(fast.FetchFailed) as err:
        probe(Refusing())
    assert "SECRET-TOKEN" not in str(err.value)
    assert "token" not in str(err.value).lower()
    assert "Vote/list" in str(err.value)  # the public URL is named


# --- the command line -----------------------------------------------------------------------------

MAINS = (
    (al_live, al_live.SOURCE, al_live.AL),
    (nd_live, nd_live.SOURCE, nd_live.ND),
    (ct_live, ct_live.SOURCE, ct_live.CT),
    (ga_live, ga_live.SOURCE, ga_live.GA),
)


@pytest.mark.parametrize(("module", "source", "jurisdiction"), MAINS)
def test_main_without_arguments_takes_the_old_path(
    monkeypatch: Any, module: Any, source: str, jurisdiction: str
) -> None:
    seen: dict[str, Any] = {}

    def fake_main(argv: list[str], **kw: Any) -> int:
        seen["argv"] = argv
        seen.update(kw)
        return 0

    monkeypatch.setattr(fast, "main", fake_main)
    assert module.main([]) == 0
    assert seen["argv"] == []  # no --hours: one cron start
    assert seen["source"] == source
    assert seen["jurisdiction_id"] == jurisdiction
    assert seen["probe"] is not None


class FakeConn:
    def close(self) -> None:
        return None


def test_massachusetts_main_without_hours_takes_the_old_path(monkeypatch: Any) -> None:
    """The runner prints each result, so its `main([])` stays its own one-run path (as
    `run_votes` returns a backfill result and a live one)."""
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(ma_live, "connect", lambda url: FakeConn())
    monkeypatch.setattr(ma_live, "_store", lambda: None)
    monkeypatch.setattr(ma_live, "PoliteClient", lambda *a, **k: object())
    monkeypatch.setattr(ma_live, "live_user_agent", lambda: "Kestrel/test")
    monkeypatch.setattr(ma_live, "run_votes", lambda *a, **k: calls.append(k) or [])
    assert ma_live.main([]) == 0
    assert calls == [{}]  # one pass, no probe note
    assert ma_live.main(["extra"]) == 2
