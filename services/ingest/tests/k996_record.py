"""Record the New York lobbying fixtures once from data.ny.gov (AGENTS.md rule 14):

    uv run python services/ingest/tests/k996_record.py services/ingest/tests/fixtures/states/ny

The requests are the loader's own, narrowed to a few reports by id, so the tests replay the real
URLs. The names of public corporations' employees, which no stored row holds, are replaced."""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlencode

from kestrel_ingest.lobbying.states import new_york as ny
from kestrel_ingest.lobbying.states.record import Recorder

UBER = 689200  # one report, seven lobbyists
AMENDED = (643987, 645611)  # the pay was corrected; one lobbyist, 42 bills
FIRM, ITS_CLIENT = 646323, 646324  # a firm hired another for a client that reports paying the firm
REPEATED = 671868  # itemized expenses, two of them alike
EARLIER = (644096, 667967)  # an amended half of the year before
CORPORATIONS = (652685, 682936)  # one public corporation in two years

ONLY = {
    ny.CLIENTS.id: f"{ny.ID} in({UBER},{AMENDED[0]},{AMENDED[1]},{FIRM},{ITS_CLIENT},{REPEATED},"
    f"{EARLIER[0]},{EARLIER[1]})",
    ny.CORPORATIONS.id: f"{ny.ID} in({CORPORATIONS[0]},{CORPORATIONS[1]})",
}
SPAN = 1_000_000


class NewYorkRecorder(Recorder):
    def __init__(self, out: Path) -> None:
        super().__init__(out)
        self.run = SimpleNamespace(id=1, counts=Counter())

    def narrowed(self, dataset: ny.Dataset, body: bytes) -> bytes:
        """What the portal states of the whole dataset, restated for the recorded reports alone from
        a count of its own. The other columns go: they list names."""
        focus, item = dataset.focus, dataset.item[0]
        select = (
            f"count(*) as n,count({item}) as items,"
            f"sum(case({focus}='State Bill',1,true,0)) as bills"
        )
        params = urlencode({"$select": select, "$where": ONLY[dataset.id]})
        (n,) = json.loads(self.body(f"https://{ny.HOST}/resource/{dataset.id}.json?{params}"))
        columns = [c for c in json.loads(body)["columns"] if c["fieldName"] in (ny.ID, item, focus)]
        for c in columns:
            c["cachedContents"] = {
                "count": n["n"],
                "non_null": n["items"] if c["fieldName"] == item else n["n"],
                "top": [{"item": "State Bill", "count": n["bills"]}]
                if c["fieldName"] == focus
                else [],
            }
        return json.dumps({"id": dataset.id, "columns": columns}).encode()

    def body(self, url: str) -> bytes:
        body = super().body(url)
        for dataset in ny.DATASETS:
            if url == ny.totals_url(dataset.id):
                return self.narrowed(dataset, body)
        return body

    def save(self, url: str, body: bytes) -> None:
        if ny.CORPORATIONS.id in url and "resource" in url:
            rows = json.loads(body)
            staff = ny.CORPORATIONS.staff
            names = sorted({r[staff] for r in rows if r.get(staff)})
            for row in rows:
                if row.get(staff):
                    row[staff] = f"Employee {names.index(row[staff]) + 1}"
            body = json.dumps(rows, ensure_ascii=False).encode()
        super().save(url, body)


def main() -> None:
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    rec: Any = NewYorkRecorder(out)
    ny.Portal.kept = lambda self, asked: None  # type: ignore[method-assign]  # no database here
    loader = ny.NewYork(span=SPAN, only=ONLY)
    loader.read("2024", 2017, rec, {})
    if isinstance(loader._read, tuple) and isinstance(loader._read[2], Exception):
        raise loader._read[2]
    rec.close()


if __name__ == "__main__":
    main()
