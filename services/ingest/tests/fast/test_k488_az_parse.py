"""K-488 Arizona legservice: the client and the parser, with no database (decision 0540).

Every fixture in `fixtures/az_legservice/` is real: the bills, listings and sessions recorded
2026-12-04 with `record.py` (the 57th Legislature's second session, ID 130), the fault with a
made-up login and the WSDL from its public `?WSDL` (see the folder's README for what is trimmed
and which 'before' files are cut from a recording). The expected actions are the ones Open States
stored for the same bills, read from production on 2026-12-04, so the action hashes match.
"""

from __future__ import annotations

import base64
import io
import re
import urllib.error
import urllib.request
from datetime import date
from email.message import Message
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.adapters.az_legservice import endpoints, live
from kestrel_ingest.adapters.az_legservice import parse as p

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "az_legservice"
OPS = ("BillInfo", "StandingByBillNum", "FloorActionsByBill")


def body(op: str, name: str, suffix: str = "") -> bytes:
    return (FIXTURES / f"{op}-130-{name}{suffix}.xml").read_bytes()


def bill(name: str, suffix: str = "", today: date = date(2026, 12, 4), **swap: bytes) -> Any:
    return p.parse_bill(
        *[swap.get(op) or body(op, name, suffix) for op in OPS],
        session="57th-2nd-regular",
        session_year=2026,
        today=today,
    )


def actions(snap: Any) -> list[str]:
    return [
        f"{a.acted_on}|{a.chamber_id or '-'}|{a.description}|{','.join(a.classification)}"
        for a in snap.actions
    ]


# --- the WSDL: the operations the adapter calls exist, with the parameters it sends --------------


def test_every_operation_the_adapter_calls_is_in_the_wsdl() -> None:
    import xml.etree.ElementTree as ET

    xs = "{http://www.w3.org/2001/XMLSchema}"
    root = ET.parse(FIXTURES / "legservice.wsdl").getroot()
    params: dict[str, list[str]] = {}
    for el in root.iter(f"{xs}element"):
        seq = el.find(f"{xs}complexType/{xs}sequence")
        if el.get("name") and seq is not None:
            params[str(el.get("name"))] = [str(c.get("name")) for c in seq.findall(f"{xs}element")]
    bill_ops = (*endpoints.PER_BILL, endpoints.FLOOR_VOTES, endpoints.STANDING_VOTES)
    for op in bill_ops:
        assert params[op] == ["SessionID", "BillNum"], op
    assert params[endpoints.BILLS_UPDATED] == ["SessionID", "UpdatedDate"]
    assert params[endpoints.BILLS_BY_SESSION] == ["SessionID"]
    # An operation with no parameters has an empty element (no sequence).
    names = {str(e.get("name")) for e in root.iter(f"{xs}element")}
    assert endpoints.SESSIONS in names and endpoints.SESSIONS not in params
    header = {str(c.get("name")) for c in root.iter(f"{xs}element") if c.get("name")}
    assert {"UserName", "Password", "SOAPLegServiceHeader"} <= header


# --- the credentials ------------------------------------------------------------------------------


def test_credentials_come_from_the_environment_else_the_key_file(tmp_path: Path) -> None:
    keys = tmp_path / "keys.env"
    assert endpoints.credentials({"OPENSTATES_KEYS_FILE": str(keys)}) is None
    assert (
        endpoints.credentials({"ARIZONA_API_USER": "test-user", "OPENSTATES_KEYS_FILE": str(keys)})
        is None
    )
    env = {
        "ARIZONA_API_USER": "test-user",
        "ARIZONA_API_PASSWORD": "not-a-real-password-$#",
        "OPENSTATES_KEYS_FILE": "x",
    }
    assert endpoints.credentials(env) == ("test-user", "not-a-real-password-$#")
    b64 = lambda s: base64.b64encode(s.encode()).decode()  # noqa: E731
    keys.write_text(
        f"INDIANA_API_KEY=not-a-real-key\nARIZONA_API_USER_B64={b64('test-user')}\n"
        f"ARIZONA_API_PASSWORD_B64={b64('not-a-real-password b=c$#!')}\n"
    )
    assert endpoints.credentials({"OPENSTATES_KEYS_FILE": str(keys)}) == (
        "test-user",
        "not-a-real-password b=c$#!",
    )
    keys.write_text(f"ARIZONA_API_USER_B64={b64('test-user')}\n")
    assert endpoints.credentials({"OPENSTATES_KEYS_FILE": str(keys)}) is None


def test_a_missing_credential_skips_arizona(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    monkeypatch.delenv("ARIZONA_API_USER", raising=False)
    monkeypatch.setenv("ARIZONA_API_PASSWORD", "not-a-real-password")
    monkeypatch.setenv("OPENSTATES_KEYS_FILE", str(tmp_path / "none.env"))

    def no_run(*a: Any, **k: Any) -> int:
        raise AssertionError("a run started without credentials")

    monkeypatch.setattr(live.fast, "main", no_run)
    assert live.main([]) == 0
    assert "az-legservice: skipped: no credentials" in capsys.readouterr().out


# --- the client -----------------------------------------------------------------------------------


class _Answer:
    def __init__(self, status: int, body: bytes) -> None:
        self.status = status
        self.body = body
        self.headers = Message()
        self.headers["Content-Type"] = "text/xml; charset=utf-8"

    def read(self) -> bytes:
        return self.body

    def __enter__(self) -> _Answer:
        return self

    def __exit__(self, *_: object) -> None:
        pass


def _client(answer: Any, seen: list[urllib.request.Request]) -> endpoints.AzLegHttp:
    def opener(request: urllib.request.Request, timeout: float) -> Any:
        seen.append(request)
        if isinstance(answer, Exception):
            raise answer
        return answer

    client = endpoints.AzLegHttp(
        "Kestrel/test", "test-user", "not-a-real-password&<x>", opener=opener
    )
    client._wait = lambda host: None  # type: ignore[method-assign]
    return client


def test_a_call_posts_soap_with_the_header_and_stores_a_key_free_url() -> None:
    seen: list[urllib.request.Request] = []
    body = (FIXTURES / "Sessions.xml").read_bytes()
    resp = _client(_Answer(200, body), seen).call(
        "BillInfo", {"SessionID": 131, "BillNum": "HB2001"}
    )
    assert resp.status == 200 and resp.body == body
    assert resp.url == f"{endpoints.SERVICE}?op=BillInfo&SessionID=131&BillNum=HB2001"
    (req,) = seen
    assert req.full_url == endpoints.SERVICE and req.get_method() == "POST"
    assert req.get_header("Soapaction") == '"http://azleg.gov/webservices/BillInfo"'
    assert req.get_header("User-agent") == "Kestrel/test"
    sent = bytes(req.data or b"").decode()
    # The password is XML-escaped in the header; the parameters are in the WSDL's order.
    assert (
        "<UserName>test-user</UserName><Password>not-a-real-password&amp;&lt;x&gt;</Password>"
        in sent
    )
    assert '<BillInfo xmlns="http://azleg.gov/webservices/"><SessionID>131</SessionID>' in sent
    assert "not-a-real-password" not in resp.url


def test_the_real_login_fault_raises_credentials_rejected() -> None:
    fault = (FIXTURES / "fault-login.xml").read_bytes()
    err = urllib.error.HTTPError(endpoints.SERVICE, 500, "error", Message(), io.BytesIO(fault))
    err.headers["Content-Type"] = "text/xml"
    with pytest.raises(endpoints.CredentialsRejected, match="Invalid creditials"):
        _client(err, []).call("Sessions")


def test_another_fault_is_a_soap_fault_and_never_holds_the_password() -> None:
    fault = (
        (FIXTURES / "fault-login.xml")
        .read_bytes()
        .replace(
            b"Invalid creditials provided.", b"Session not-a-real-password&amp;&lt;x&gt; not found"
        )
    )
    err = urllib.error.HTTPError(endpoints.SERVICE, 500, "error", Message(), io.BytesIO(fault))
    with pytest.raises(endpoints.SoapFault) as raised:
        _client(err, []).call("BillInfo", {"SessionID": 1, "BillNum": "HB1"})
    assert "not-a-real-password" not in str(raised.value)


def test_a_redirect_is_never_followed() -> None:
    with pytest.raises(endpoints.RedirectRefused):
        _client(endpoints.RedirectRefused("302"), []).call("Sessions")


def test_the_written_grant_covers_the_service_path_only() -> None:
    """robots.txt disallows /xml/ for every agent; the Legislature's grant (decision 0540)
    opens the service URL and nothing else, so another /xml/ page still goes to robots.txt."""
    client = _client(_Answer(200, b""), [])
    assert client.allowed(endpoints.SERVICE)
    robots = b"User-agent: *\nCrawl-delay: 120\nDisallow: /xml/\nDisallow: /search/\n"
    client._robots["www.azleg.gov"] = __import__("kestrel_ingest.robots").robots.parse(
        robots.decode()
    )
    assert client.allowed(endpoints.SERVICE)
    assert not client.allowed("https://www.azleg.gov/xml/Sessions.asp")
    assert not client.allowed("http://www.azleg.gov/xml/legservice.asmx")  # TLS only
    assert client.allowed("https://www.azleg.gov/legtext/58leg/1R/bills/HB2001P.pdf")


def test_the_pace_is_never_faster_than_one_call_a_second() -> None:
    fast_client = endpoints.AzLegHttp("Kestrel/test", "u", "p", min_interval=0.1)
    assert fast_client.interval("www.azleg.gov") >= 1.0


# --- the records reader ---------------------------------------------------------------------------


def _envelope(op: str, inner: str) -> bytes:
    return (
        '<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body>'
        f'<{op}Response xmlns="http://azleg.gov/webservices/"><{op}Result>{inner}</{op}Result>'
        f"</{op}Response></soap:Body></soap:Envelope>"
    ).encode()


def test_records_read_a_dataset_attributes_and_escaped_xml_alike() -> None:
    dataset = (
        '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"><xs:element name="Table"/>'
        "</xs:schema>"
        '<diffgr:diffgram xmlns:diffgr="urn:schemas-microsoft-com:xml-diffgram-v1">'
        '<NewDataSet><Table diffgr:id="Table1"><BILLNUMBER>HB2001</BILLNUMBER></Table>'
        '<Table diffgr:id="Table2"><BILLNUMBER>SB 1001</BILLNUMBER></Table></NewDataSet>'
        "</diffgr:diffgram>"
    )
    attributes = '<Bills><Bill BillNumber="HB2001"/><Bill BillNumber="SB1001"/></Bills>'
    escaped = "&lt;Bills&gt;&lt;Bill&gt;&lt;BillNum&gt;HB2001&lt;/BillNum&gt;&lt;/Bill&gt;" + (
        "&lt;Bill&gt;&lt;BillNum&gt;SB1001&lt;/BillNum&gt;&lt;/Bill&gt;&lt;/Bills&gt;"
    )
    for inner in (dataset, attributes, escaped):
        body = _envelope("BillsBySessionID", inner)
        assert p.bill_numbers(body, "BillsBySessionID") == ["HB2001", "SB1001"], inner


def test_a_listing_with_rows_but_no_bill_numbers_has_changed_shape() -> None:
    body = _envelope("BillsBySessionID", "<Bills><Bill><Measure>HB2001</Measure></Bill></Bills>")
    with pytest.raises(p.ShapeChanged):
        p.bill_numbers(body, "BillsBySessionID")
    assert p.bill_numbers(_envelope("BillsBySessionID", ""), "BillsBySessionID") == []
    with pytest.raises(p.ShapeChanged):
        p.rows(b"<html>Service Unavailable</html>", "BillInfo")


# --- sessions and identity ------------------------------------------------------------------------


def test_sessions_map_to_open_states_identifiers() -> None:
    found = p.sessions((FIXTURES / "Sessions.xml").read_bytes())
    assert found["57th-2nd-regular"] == 130 and found["58th-1st-regular"] == 131
    assert found["55th-1st-special"] == 124
    rec = p.Record(
        "session",
        {"sessionid": "140", "name": "2028 - Fifty-eighth Legislature - Third Special Session"},
    )
    assert p.session_identifier(rec) == "58th-3rd-special"
    rec = p.Record("session", {"legislature": "57", "session": "1st Regular Session"})
    assert p.session_identifier(rec) == "57th-1st-regular"
    # The IDs Open States reads, as the fallback.
    assert live.KNOWN_SESSION_IDS["57th-2nd-regular"] == 130
    assert p.session_start(2026) == date(2026, 1, 12) and p.session_start(2027) == date(2027, 1, 11)


def test_the_listings_read_bill_numbers_and_stamps() -> None:
    listing = (FIXTURES / "BillsBySessionID-130-new.xml").read_bytes()
    assert p.bill_numbers(listing, "BillsBySessionID") == [
        "HB2001", "HB2003", "HB4161", "HCR2001", "HR2001", "SB1001", "SB1216", "SCM1001"
    ]  # fmt: skip
    updated = (FIXTURES / "BillsUpdated-130.xml").read_bytes()
    stamps = {
        r.get("billnumber"): r.get("lastupdated")
        for r in p.rows(updated, "BillsUpdated")
        if r.get("billnumber")
    }
    assert stamps == {"HCR2001": "2026-10-21T14:37:03.230", "HR2001": "2026-10-21T14:37:03.230"}


def test_the_followed_session_turns_on_december_first() -> None:
    assert p.regular_session(date(2026, 11, 30)) == ("57th-2nd-regular", 2026)
    assert p.regular_session(date(2026, 12, 1)) == ("58th-1st-regular", 2027)
    assert p.regular_session(date(2027, 6, 1)) == ("58th-1st-regular", 2027)
    assert p.regular_session(date(2027, 12, 4)) == ("58th-2nd-regular", 2028)
    assert p.session_name("58th-1st-regular") == "58th Legislature - First Regular Session"


def test_bill_identity_matches_open_states() -> None:
    """Rule 6: the session, type and number; Arizona's types as Kestrel stores them."""
    assert p.split_name("HB 2001") == ("HB", 2001)
    assert p.split_name("hcr2001") == ("HCR", 2001)
    assert p.split_name("SCM1001") == ("SCM", 1001)
    assert p.canonical("SB01001") == "SB1001"
    key = p.bill_key("57th-2nd-regular", "HCM2003")
    assert (key.chamber_id, key.bill_type, key.base_number) == ("az-lower", "HCM", 2003)
    with pytest.raises(p.ShapeChanged):
        p.split_name("EO2027-01")


# --- one bill -------------------------------------------------------------------------------------


def test_a_bill_parses_into_the_actions_open_states_stores() -> None:
    """HB 2003: both chambers, a conference, a veto. Every action as Open States stored it."""
    snap = bill("HB2003")
    assert snap.identifier == "HB 2003" and snap.session_identifier == "57th-2nd-regular"
    assert snap.title == "driver license instruction permit; age"
    assert snap.classification == ("bill",) and snap.introduced_on == date(2025, 11, 17)
    assert actions(snap) == [
        "2025-11-17|az-lower|Prefiled.|filing",
        "2026-01-12|az-lower|House First Reading.|reading-1",
        "2026-01-13|az-lower|House Second Reading|reading-2",
        "2026-01-28|az-lower|DP|committee-passage",
        "2026-02-09|az-lower|House Placed on Consent Calendar|",
        "2026-02-23|az-lower|DPA|amendment-passage",  # Committee of the Whole
        "2026-02-24|az-lower|PASSED|passage,reading-3",
        "2026-02-24|az-lower|Transmit to Senate|",  # on the sending chamber
        "2026-03-02|az-upper|Senate First Reading|reading-1",
        "2026-03-03|az-upper|Senate Second Reading|reading-2",
        "2026-03-10|az-upper|DP|committee-passage",
        "2026-04-02|az-upper|DP|",  # the Committee of the Whole's DP is no passage
        "2026-04-08|az-upper|DPA|amendment-passage",
        "2026-04-08|az-upper|PASSED|passage,reading-3",
        "2026-04-08|az-upper|Transmit to House|",
        "2026-06-09|az-upper|PASSED|passage",  # final reading: 30 voters, no transmittal
        "2026-06-11|az-lower|PASSED|passage",
        "2026-06-12|-|Transmit to Governor|executive-receipt",
        "2026-06-19|-|Vetoed by Governor|executive-veto",
    ]
    # C&P (Rules) and PFC write nothing, as in Open States.
    assert snap.actions[3].committee_ref == "Transportation & Infrastructure"
    assert [(v.version_label, v.version_date, v.media_type) for v in snap.versions] == [
        ("Introduced Version", date(2026, 1, 15), "application/pdf"),
        ("House Engrossed Version", date(2026, 2, 23), "application/pdf"),
        ("Senate Engrossed Version", date(2026, 4, 7), "application/pdf"),
        ("Conference Engrossed Version", date(2026, 4, 16), "application/pdf"),
    ]
    assert snap.versions[0].url == "https://www.azleg.gov/legtext/57leg/2R/bills/hb2003p.pdf"
    assert [(s.name_raw, s.kind, s.source_member_id) for s in snap.sponsors] == [
        ("Nick Kupper", "primary", "74")
    ]


def test_every_recorded_bill_matches_open_states() -> None:
    assert actions(bill("HB4161")) == [
        "2026-06-09|az-lower|House First Reading.|reading-1",  # introduced in session: no prefile
        "2026-06-10|az-lower|House Second Reading|reading-2",
        "2026-06-10|az-lower|DP|committee-passage",
        "2026-06-11|az-upper|Senate First Reading|reading-1",
        "2026-06-11|az-lower|DP|",
        "2026-06-11|az-lower|PASSED|passage,reading-3",
        # A miscellaneous PASSED (no roll call, after the transmittal) and the third reading.
        "2026-06-11|az-upper|PASSED|passage,reading-3",
        "2026-06-11|-|Transmit to Governor|executive-receipt",
        "2026-06-11|az-upper|Transmit to House|",
        "2026-06-11|az-lower|Transmit to Senate|",
        "2026-06-13|-|Signed by Governor|executive-signature",
    ]
    hcr = actions(bill("HCR2001"))
    assert hcr[-7:] == [
        "2026-03-18|az-upper|DPA|amendment-passage",  # a Senate committee, after transmittal
        "2026-06-12|az-upper|DPA|amendment-passage",
        "2026-06-12|az-upper|FAILED|failure",  # a floor motion
        "2026-06-12|az-upper|PASSED|passage,reading-3",
        "2026-06-12|az-lower|PASSED|passage",  # concurrence (no roll call) and final reading
        "2026-06-12|az-upper|Transmit to House|",
        "2026-06-15|-|Transmit to Secretary of State|executive-receipt",
    ]
    assert actions(bill("HR2001")) == [
        "2025-12-18|az-lower|Prefiled.|filing",
        "2026-03-18|az-lower|House First Reading Waived|reading-1",
        "2026-03-18|az-lower|House Second Reading Waived.|reading-2",
        "2026-03-18|az-lower|PASSED|passage,reading-3",
        "2026-03-18|-|Transmit to Secretary of State|executive-receipt",
    ]
    sb1216 = actions(bill("SB1216"))
    assert "2026-02-12|az-upper|W/D|withdrawal" in sb1216
    assert "2026-03-16|az-lower|DP|committee-passage" in sb1216
    assert sb1216[0] == "2026-01-21|az-upper|Senate First Reading|reading-1"
    hb4161 = bill("HB4161")
    assert [(s.name_raw, s.kind) for s in hb4161.sponsors][:2] == [
        ("David Livingston", "primary"),  # PZ: a prime sponsor
        ("Michael Carbone", "cosponsor"),
    ]


def test_resolutions_memorials_and_an_empty_bill() -> None:
    assert bill("HCR2001").classification == ("concurrent resolution",)
    hr = bill("HR2001")
    assert hr.classification == ("resolution",) and hr.simple_resolution
    scm = bill("SCM1001")
    assert scm.classification == ("concurrent memorial",) and scm.origin_chamber_id == "az-upper"
    assert scm.title == "Donald J. Trump highway"
    empty = re.sub(rb"<BILL .*</BILL>", b"", body("BillInfo", "HB2001"), flags=re.S)
    assert bill("HB2001", BillInfo=empty) is None
    assert bill("HB2001", today=date(2027, 1, 2)).session_ended
    assert not bill("HB2001", today=date(2026, 6, 11)).session_ended


def test_a_missing_field_has_changed_shape() -> None:
    standing = re.sub(
        rb"<Committee_Name>[^<]*</Committee_Name>", b"", body("StandingByBillNum", "HB2003")
    )
    with pytest.raises(p.ShapeChanged, match="committeename"):
        bill("HB2003", StandingByBillNum=standing)
    info = body("BillInfo", "HB2003").replace(b'Bill_Number="HB2003" ', b"")
    with pytest.raises(p.ShapeChanged, match="billnumber"):
        bill("HB2003", BillInfo=info)
    with pytest.raises(p.ShapeChanged):
        bill("HB2003", FloorActionsByBill=b"<html>Service Unavailable</html>")


def test_an_unfiled_number_fault_carries_the_exact_text_live_matches() -> None:
    # K-899 (decision 0802): live.py treats only this exact message from BillInfo as unfiled.
    fault = (
        (FIXTURES / "fault-login.xml")
        .read_bytes()
        .replace(b"Invalid creditials provided.", b"Invalid Bill Number value.")
    )
    err = urllib.error.HTTPError(endpoints.SERVICE, 500, "error", Message(), io.BytesIO(fault))
    params = {"SessionID": 131, "BillNum": "HCR2001"}
    with pytest.raises(endpoints.SoapFault) as raised:
        _client(err, []).call(endpoints.BILL_INFO, params)
    info = endpoints.call_url(endpoints.BILL_INFO, params)
    assert str(raised.value) == f"{info}: Invalid Bill Number value."
