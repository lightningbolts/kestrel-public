"""Record the 2026 session fixtures once (AGENTS.md rule 14). Tests never call the source.

    uv run python -m kestrel_ingest.adapters.wa_wslws.record services/ingest/tests/fixtures/wa_wslws

For each sample bill it saves, under `<out>/2025-26/<number>/`:

* `legislation.xml`, `sponsors.xml`, `rollcalls.xml`, `hearings.xml`, `documents.xml`: the
  bill as the source published it after the 2026 session.
* `history.xml`: the full history from 2025-01-01 to 2026-12-31. This is the "stored bill
  history" the replay check compares against.
* `asof/<date>.xml.gz`: the history as the source returns it with that end date, for
  2025-12-31 (the state before the 2026 session) and for every 2026 day the bill had an
  action. The replay harness feeds these in date order.

and under `<out>/feeds/` one day of the changed-since feeds, and under `<out>/live/` the feeds
the live runner polls (K-05b). For K-15 it also saves the
members and committees of both chambers under `<out>/roster/`, and a few bills' committee
reports (the signatures) under `<out>/reports/<number>/`, and the cutoff calendars page with
the 2019 to 2026 calendars under `<out>/cutoffs/` (decision 0135). `manifest.json` records each
file's URL, fetch time, HTTP status, media type, and the SHA-256 of the body as received.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import re
import sys
import xml.etree.ElementTree as ET
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from kestrel_ingest.adapters.wa_wslws import endpoints
from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, PoliteClient

BIENNIUM = "2025-26"
HISTORY_BEGIN = date(2025, 1, 1)
HISTORY_END = date(2026, 12, 31)
BEFORE_SESSION = date(2025, 12, 31)
SESSION_YEAR = 2026

# The sample: a mix of outcomes and measure types from the 2026 session.
SAMPLE = {
    1710: "E3SHB, three substitutes, engrossed, Senate amendments concurred, signed",
    1634: "E3SHB, third substitute",
    1210: "2ESHB, second engrossed",
    1903: "E2SHB, partial veto",
    2215: "E2SHB, partial veto, House refused to concur, Senate receded",
    1923: "2SHB, Senate refused to recede",
    1295: "ESHB, Senate receded",
    1128: "2SHB, House concurred in Senate amendments",
    2317: "EHB, prefiled, vote on third reading reconsidered",
    2156: "EHB, vote on final passage reconsidered",
    2090: "HB introduced in 2026, died in committee",
    2093: "HB introduced in 2026, died in committee",
    2294: "EHB, prefiled for introduction",
    2426: "HB signed by the Speaker and President after sine die",
    2689: "SHB, introduced late in the session",
    1101: "HB, committee relieved of further consideration",
    4665: "HR, House resolution adopted",
    4409: "HCR, concurrent resolution filed with Secretary of State",
    4001: "SHJM, joint memorial",
    4000: "HJM carried over with no 2026 action",
    5001: "SB carried over with no 2026 action",
    5002: "SB carried over with no 2026 action",
    5105: "2ESSB, signed",
    5998: "ESSB, conference committee, partial veto",
    6005: "ESSB, conference committee, partial veto",
    6246: "ESB, partial veto",
    5000: "passed the Senate, returned to Rules by resolution in the House",
    5081: "passed the origin chamber, died in the opposite chamber",
    5251: "SB, referred after Senate committee reorganization",
    5963: "prefiled, signed",
    6132: "SB, committee relieved of further consideration",
    6355: "SB held at the desk",
    6357: "SB introduced late in the session",
    6024: "ESB, second reading consent calendar",
    8705: "SR, Senate resolution adopted",
    8408: "SCR, referred to Rules on motion",
    8003: "SSJM, joint memorial on second reading",
    9016: "SGA, term expired",
    9018: "SGA, confirmed",
}

NS = {"w": endpoints.NS}


class Recorder:
    def __init__(self, out: Path) -> None:
        self.out = out
        self.client = PoliteClient(FIXTURE_RECORDING_USER_AGENT)
        manifest_path = out / "manifest.json"
        self.manifest: dict[str, dict[str, object]] = (
            json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
        )

    def save(self, rel: str, url: str) -> bytes:
        path = self.out / rel
        if rel in self.manifest and path.exists():  # recorded already: never fetch twice
            data = path.read_bytes()
            return gzip.decompress(data) if rel.endswith(".gz") else data
        resp = self.client.get(url)
        if resp.status != 200:
            raise RuntimeError(f"{url}: HTTP {resp.status}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(gzip.compress(resp.body, mtime=0) if rel.endswith(".gz") else resp.body)
        self.manifest[rel] = {
            "url": url,
            "fetched_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "http_status": resp.status,
            "media_type": resp.media_type,
            "sha256": hashlib.sha256(resp.body).hexdigest(),
        }
        self.write_manifest()
        print(f"{rel} ({len(resp.body)} bytes)", flush=True)
        return resp.body

    def write_manifest(self) -> None:
        text = json.dumps(dict(sorted(self.manifest.items())), indent=1) + "\n"
        (self.out / "manifest.json").write_text(text)

    def record_bill(self, number: int) -> None:
        base = f"{BIENNIUM}/{number}"
        leg = self.save(f"{base}/legislation.xml", endpoints.legislation(BIENNIUM, number))
        root = ET.fromstring(leg)
        first = root.find("w:Legislation/w:BillId", NS)
        if first is None or not first.text:
            raise RuntimeError(f"no legislation for {number}")
        # Sponsors hang off the original bill id, without a version prefix: 'HB 1710'.
        original = (
            re.sub(r"^\d?E?\d?S?(?=[HS])", "", first.text)
            if number < endpoints.APPOINTMENT_FLOOR
            else first.text
        )
        self.save(f"{base}/sponsors.xml", endpoints.sponsors(BIENNIUM, original))
        self.save(f"{base}/rollcalls.xml", endpoints.roll_calls(BIENNIUM, number))
        self.save(f"{base}/hearings.xml", endpoints.hearings(BIENNIUM, number))
        if number < endpoints.APPOINTMENT_FLOOR:  # appointments have no bill documents (HTTP 400)
            self.save(f"{base}/documents.xml", endpoints.documents(BIENNIUM, number))
        history = self.save(
            f"{base}/history.xml",
            endpoints.status_changes(BIENNIUM, number, HISTORY_BEGIN, HISTORY_END),
        )
        days = {BEFORE_SESSION}
        for el in ET.fromstring(history).findall("w:LegislativeStatus/w:ActionDate", NS):
            day = date.fromisoformat((el.text or "")[:10])
            if day.year == SESSION_YEAR:
                days.add(day)
        for day in sorted(days):
            self.save(
                f"{base}/asof/{day.isoformat()}.xml.gz",
                endpoints.status_changes(BIENNIUM, number, HISTORY_BEGIN, day),
            )

    def record_feeds(self) -> None:
        day = date(2026, 3, 25)
        self.save(
            f"feeds/status-changes-{day.isoformat()}.xml",
            endpoints.status_changes_by_date(BIENNIUM, day, day),
        )
        since = date(2026, 3, 20)
        self.save(
            f"feeds/introduced-since-{since.isoformat()}.xml", endpoints.introduced_since(since)
        )

    def record_roster(self) -> None:
        """K-15: both chambers' members, the active committees, and each committee's members,
        under `roster/`."""
        for agency in ("House", "Senate"):
            low = agency.lower()
            self.save(f"roster/{low}-members.xml", endpoints.members(BIENNIUM, agency))
            listing = self.save(f"roster/{low}-committees.xml", endpoints.committees(agency))
            for el in ET.fromstring(listing).findall("w:Committee", NS):
                name = (el.findtext("w:Name", "", NS) or "").strip()
                acronym = (el.findtext("w:Acronym", "", NS) or "").strip()
                self.save(
                    f"roster/{low}-committee-{acronym}.xml",
                    endpoints.committee_members(agency, name),
                )

    def record_reports(self, number: int) -> None:
        """K-15: the bill report listing and every "Reported by" committee report, under
        `reports/<number>/`. The reports carry the committee signatures."""
        listing = self.save(
            f"reports/{number}/listing.xml", endpoints.bill_reports(BIENNIUM, number)
        )
        for el in ET.fromstring(listing).findall("w:LegislativeDocument", NS):
            if not (el.findtext("w:Description", "", NS) or "").startswith("Reported by"):
                continue
            name = (el.findtext("w:Name", "", NS) or "").strip()
            url = endpoints.https((el.findtext("w:HtmUrl", "", NS) or "").strip())
            self.save(f"reports/{number}/{name}.htm.gz", url)

    def record_cutoffs(self) -> None:
        """The cutoff calendars page and the calendars of 2019 to 2026 (F-18, decision 0135)."""
        from kestrel_ingest.adapters.wa_wslws.cutoffs import (
            CUTOFF_CALENDARS_URL,
            calendar_links,
            wanted_years,
        )

        links = calendar_links(self.save("cutoffs/cutoff-calendars.html.gz", CUTOFF_CALENDARS_URL))
        for year in wanted_years("2025-26"):
            self.save(f"cutoffs/{year}.pdf.gz", links[year])

    def record_live(self) -> None:
        """K-05b: the change feeds the live runner polls, under `live/`.

        * The status-change feed for 2026-02-11 alone, then for 2026-02-11 to 2026-02-12: the
          same feed read on two polls, the second with a day of new lines.
        * Bills introduced since 2026-02-11.
        * The committee meetings from 2026-02-11 for three weeks, and the agenda of the
          2026-02-20 SGTE meeting (HB 1710).
        * Every bill of 2025 and 2026, the list the first run backfills."""
        self.save(
            "live/status-changes-2026-02-11.xml",
            endpoints.status_changes_by_date(BIENNIUM, LIVE_DAY, LIVE_DAY),
        )
        self.save(
            "live/status-changes-2026-02-11-to-2026-02-12.xml",
            endpoints.status_changes_by_date(BIENNIUM, LIVE_DAY, LIVE_NEXT),
        )
        self.save("live/introduced-since-2026-02-11.xml", endpoints.introduced_since(LIVE_DAY))
        self.save(
            "live/meetings-2026-02-11-to-2026-03-04.xml",
            endpoints.committee_meetings(LIVE_DAY, LIVE_DAY + timedelta(days=21)),
        )
        self.save(
            f"live/meeting-items-{LIVE_AGENDA}.xml",
            endpoints.committee_meeting_items(LIVE_AGENDA),
        )
        for year in (2025, 2026):
            self.save(f"live/legislation-{year}.xml.gz", endpoints.legislation_by_year(year))


LIVE_DAY = date(2026, 2, 11)
LIVE_NEXT = date(2026, 2, 12)
LIVE_AGENDA = "33955"  # Senate SGTE, 2026-02-20, with HB 1710

# Bills whose committee reports are recorded for the signature tests (K-15).
REPORT_SAMPLE = [1710, 2156, 5998, 2689, 6024, 1903]


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    recorder = Recorder(Path(sys.argv[1]))
    recorder.record_roster()
    for number in REPORT_SAMPLE:
        recorder.record_reports(number)
    recorder.record_feeds()
    recorder.record_live()
    recorder.record_cutoffs()
    for number in SAMPLE:
        recorder.record_bill(number)
    return 0


if __name__ == "__main__":
    sys.exit(main())
