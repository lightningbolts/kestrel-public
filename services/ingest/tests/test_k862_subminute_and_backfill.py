"""K-862 (decision 0772): TX, AZ, and MT sub-minute poll probes."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from kestrel_ingest.adapters.az_legservice.live import UpdatedProbe
from kestrel_ingest.adapters.mt_legmt.live import ChangesProbe
from kestrel_ingest.adapters.tx_tlo.live import HistoryProbe
from kestrel_ingest.http import Response


def test_tx_history_probe_detects_change() -> None:
    class FakeSession:
        def __init__(self, answers: list[Response]) -> None:
            self.answers = list(answers)

        def get(self, url: str, *, last_modified: str | None = None, mdtm: bool = True) -> Response:
            return self.answers.pop(0)

        def close(self) -> None:
            pass

    class FakeFtp:
        def __init__(self, answers: list[Response]) -> None:
            self.session = FakeSession(answers)

        def open(self, host: str) -> FakeSession:
            return self.session

    url = "ftp://ftp.legis.state.tx.us/bills/89R/billhistory/history_periodic.xml"
    ftp = FakeFtp(
        [
            Response(url, 200, "application/xml", b"<a/>", None, "20261215010000"),
            Response(url, 304, None, b"", None, "20261215010000"),
            Response(url, 200, "application/xml", b"<b/>", None, "20261215020000"),
        ]
    )
    probe = HistoryProbe(ftp=ftp)
    assert probe(None) is False  # no sessions noted yet
    probe.note(["89R"])
    assert probe(None) is False  # baseline
    assert probe(None) is False  # 304 unchanged
    assert probe(None) is True  # changed body


def test_az_updated_probe_detects_change() -> None:
    def soap(bills: list[tuple[str, str]]) -> bytes:
        items = "".join(
            f"<Table><BillNumber>{n}</BillNumber><LastUpdated>{s}</LastUpdated></Table>"
            for n, s in bills
        )
        return (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">'
            "<soap:Body><BillsUpdatedResponse><BillsUpdatedResult>"
            '<diffgr:diffgram xmlns:diffgr="urn:schemas-microsoft-com:xml-diffgram-v1">'
            f"<NewDataSet>{items}</NewDataSet></diffgr:diffgram>"
            "</BillsUpdatedResult></BillsUpdatedResponse></soap:Body></soap:Envelope>"
        ).encode()

    class FakeCaller:
        def __init__(self, bodies: list[bytes]) -> None:
            self.bodies = list(bodies)

        def call(self, op: str, params: Any = None) -> Response:
            return Response("https://az.test/soap", 200, "text/xml", self.bodies.pop(0), None, None)

    caller = FakeCaller(
        [
            soap([("HB2001", "2026-12-15T10:00:00")]),
            soap([("HB2001", "2026-12-15T10:00:00")]),
            soap([("HB2001", "2026-12-15T10:05:00")]),
        ]
    )
    probe = UpdatedProbe(caller, now=lambda: datetime(2026, 12, 15, 18, 0, tzinfo=UTC))
    assert probe(None) is False  # no session_id noted yet
    probe.note(130)
    assert probe(None) is False  # baseline
    assert probe(None) is False  # unchanged
    assert probe(None) is True  # stamp moved


def test_mt_changes_probe_detects_change() -> None:
    def page(items: list[dict[str, Any]]) -> bytes:
        return json.dumps({"content": items, "last": True, "totalElements": len(items)}).encode()

    class FakeClient:
        def __init__(self, bodies: list[bytes]) -> None:
            self.bodies = list(bodies)

        def post(self, url: str, body: bytes, media_type: str) -> Response:
            return Response(url, 200, media_type, self.bodies.pop(0), None, None)

    client = FakeClient(
        [
            page([{"id": 1, "status": "A"}]),
            page([{"id": 1, "status": "A"}]),
            page([{"id": 1, "status": "B"}]),
        ]
    )
    probe = ChangesProbe()
    assert probe(client) is False  # no params noted yet
    probe.note(2, [1], [10], datetime(2026, 12, 15, 12, 0, tzinfo=UTC))
    assert probe(client) is False  # baseline
    assert probe(client) is False  # unchanged
    assert probe(client) is True  # changed bill body
