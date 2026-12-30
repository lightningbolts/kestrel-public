"""K-497: the recorder's testimony mode, against a stand-in for the service (rule 14: no test
calls the live service). It calls only the testimony operations and Sessions, writes each answer
as received, and prints no credential and no answer text."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.adapters.az_legservice import endpoints, record
from kestrel_ingest.http import Response


class _Service:
    calls: list[str] = []

    def __init__(self, user_agent: str, user: str, password: str, **_: Any) -> None:
        assert (user, password) == ("test-user", "not-a-real-password")

    def call(self, op: str, params: Mapping[str, Any] | None = None) -> Response:
        url = endpoints.call_url(op, params or {})
        self.calls.append(url)
        return Response(url, 200, "text/xml", f"<answer op='{op}'>A Person</answer>".encode())


def test_testimony_mode_records_the_sign_ins_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(endpoints, "credentials", lambda: ("test-user", "not-a-real-password"))
    monkeypatch.setattr(endpoints, "AzLegHttp", _Service)
    _Service.calls = []
    code = record.main(
        [str(tmp_path), "--testimony", "--session", "130", "--day", "2026-02-02", "HB2003"]
    )
    assert code == 0
    assert _Service.calls == [
        endpoints.call_url("Sessions", {}),
        endpoints.call_url(
            "RequestToSpeakBySessionIDBillNum", {"SessionID": 130, "BillNum": "HB2003"}
        ),
        endpoints.call_url(
            "RequestToSpeakBySessionIDFromDate", {"SessionID": 130, "StartDate": "2026-02-02"}
        ),
        endpoints.call_url(
            "ForAgainstNeutralBySessionIDFromDate", {"SessionID": 130, "StartDate": "2026-02-02"}
        ),
    ]
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "ForAgainstNeutralBySessionIDFromDate-130-2026-02-02.xml",
        "RequestToSpeakBySessionIDBillNum-130-HB2003.xml",
        "RequestToSpeakBySessionIDFromDate-130-2026-02-02.xml",
        "Sessions.xml",
    ]
    printed = capsys.readouterr()
    for secret in ("test-user", "not-a-real-password", "A Person"):
        assert secret not in printed.out + printed.err
