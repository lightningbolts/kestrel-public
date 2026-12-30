"""Record the California lobbying fixtures once from the real file (AGENTS.md rule 14):

    python services/ingest/tests/k995_record.py services/ingest/tests/fixtures/states/ca

The zip's directory as published, and the three members cut to the reports of a few employers and to
those employers' lines in their firms' reports. Every address, phone, email and signer's name is
replaced. A test zips the members again and serves the zip by byte range.
"""

from __future__ import annotations

import argparse
import gzip
import re
from pathlib import Path

from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, PoliteClient
from kestrel_ingest.lobbying.states import california as ca

# An employer with every line of the form, one with other payments only, one that lists its firm
# again for each earlier quarter, one whose firms do not add up, three that filed a quarter twice,
# an amended report, a coalition and a spender of $5,000 or more.
FILERS = {
    "E24747", "1265187", "1467991", "E24607", "C25914", "C01289", "1281855", "1467106",
}  # fmt: skip
NAMED = re.compile(r"^(SONOMA CLEAN POWER|VICTIM POLICY INSTITUTE|NOMURA CORPORATE RESEARCH)", re.I)
SPENDERS = 2  # Form 645 filers with a bill, first in the file
YEARS = re.compile(r"/202[456] ")
PRIVATE = re.compile(r"(CITY|_ST|ZIP4|PHON|SIG_LOC|_ADR\d?|FAX|EMAIL|SIG_NAM.|PRN_NAM.|SIG_TITLE)$")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    out = parser.parse_args().out
    out.mkdir(parents=True, exist_ok=True)
    client = PoliteClient(FIXTURE_RECORDING_USER_AGENT, timeout=180)

    def get(span: str, **headers: str) -> tuple[bytes, str]:
        resp = client.get(
            ca.URL, headers={"Range": f"bytes={span}", **headers}, max_bytes=ca.MAX_BODY
        )
        assert resp.status == 206 and resp.etag
        return resp.body, resp.etag

    tail, etag = get(f"-{ca.TAIL}")
    first = tail.index(b"PK\x01\x02")
    save(out / "directory.bin.gz", tail[first:])
    entries = ca.directory(tail)

    def member(name: str) -> list[list[str]]:
        entry = entries[name]
        body, _ = get(f"{entry.start}-{entry.end - 1}", **{"If-Match": etag})
        return [raw.decode().split("\t") for raw in ca.lines(entry, body)]

    covers = member(ca.COVERS)
    head = covers[0]
    at = {c: head.index(c) for c in head}
    clients: set[str] = set()  # the chosen employers' names, to find their lines in firms' reports
    kept: dict[str, str] = {}  # report id to form
    spenders: list[str] = []
    for row in covers[1:]:
        if len(row) != len(head) or not YEARS.search(row[at["THRU_DATE"]]):
            continue
        form, filer, name = (row[at[c]] for c in ("FORM_TYPE", "FILER_ID", "FILER_NAML"))
        bills = re.search(r"[AS]B \d", row[at["LBY_ACTVTY"]])
        if form == "F645" and bills and len(spenders) < SPENDERS and filer not in spenders:
            spenders.append(filer)
        if form in ("F635", "F645") and (filer in FILERS or NAMED.match(name) or filer in spenders):
            kept[row[at["FILING_ID"]]] = form
            clients.add(ca._match_key(ca.name_of(name)))
    paid = member(ca.PAYMENTS)
    pay = {c: paid[0].index(c) for c in paid[0]}

    def wanted(row: list[str]) -> bool:
        if len(row) != len(paid[0]):
            return False
        if row[pay["FORM_TYPE"]] == "F635P3B":
            return row[pay["FILING_ID"]] in kept
        return ca._match_key(ca.name_of(row[pay["EMPLR_NAML"]])) in clients

    lines = [row for row in paid[1:] if wanted(row)]
    firms = {r[pay["FILING_ID"]] for r in lines if r[pay["FORM_TYPE"]] == "F625P2"}
    reports = [
        r for r in covers[1:]
        if len(r) == len(head) and YEARS.search(r[at["THRU_DATE"]])
        and (r[at["FILING_ID"]] in kept or r[at["FILING_ID"]] in firms)
    ]  # fmt: skip
    dated = {r[at["FILING_ID"]] for r in reports}
    save_table(out / "covers.tsv.gz", [head, *reports])
    save_table(
        out / "payments.tsv.gz", [paid[0], *(r for r in lines if r[pay["FILING_ID"]] in dated)]
    )
    entry = entries[ca.SUMMARY]
    body, _ = get(f"{entry.start}-{entry.end - 1}", **{"If-Match": etag})
    sums = [
        raw.decode().split("\t")
        for n, raw in enumerate(ca.lines(entry, body))
        if n == 0 or re.search(rb"\tF6[34]5\t", raw) and raw.split(b"\t", 1)[0].decode() in kept
    ]
    save_table(out / "summary.tsv.gz", sums)


def save_table(path: Path, rows: list[list[str]]) -> None:
    head = rows[0]
    private = [i for i, c in enumerate(head) if PRIVATE.search(c)]
    for row in rows[1:]:
        for i in private:
            if row[i].strip():
                row[i] = "REDACTED"
    save(path, "".join("\t".join(r) + "\r\n" for r in rows).encode())
    print(path.name, len(rows) - 1, "rows")


def save(path: Path, body: bytes) -> None:
    path.write_bytes(gzip.compress(body, mtime=0))


if __name__ == "__main__":
    main()
