"""Record California pubinfo fixtures once (AGENTS.md rule 14).

    python -m kestrel_ingest.adapters.ca_leginfo.record fetch <download dir> [<Day>]
    python -m kestrel_ingest.adapters.ca_leginfo.record cut <download dir> <out dir> <bill id>...
    python -m kestrel_ingest.adapters.ca_leginfo.record lobs <download dir> <out dir>

`fetch` downloads the six nightly incrementals and one full dump (`pubinfo_daily_<Day>.zip`,
about 1.1 GB; the newest one when no day is given) with the rule 13 User-Agent at 1 request per
second, and writes `headers.json` with each file's ETag and Last-Modified. It then asks for the
first incremental again with its own ETag, to check that the host answers 304.

`cut` keeps, from each downloaded zip, only the `.dat` tables the adapter reads and only the
rows of the named bills (plus the motions, the session's floors and committees, and the
agendas those rows use), so the fixtures stay far under the 1 MB limit. It writes the cut zips
and `manifest.json` (URL, ETag, Last-Modified, size and SHA-256 of the file as downloaded).
Each kept version row's bill XML (`.lob`) is kept too, under its own name (K-184).

`lobs` adds those `.lob` files to cut zips made before K-184, from the downloads they were cut
from, and updates each one's `cut_bytes` in `manifest.json`. The tables are left as they are.
Tests read the cut zips and never call the host.
"""

from __future__ import annotations

import hashlib
import io
import json
import sys
import zipfile
from datetime import UTC, datetime
from pathlib import Path

from kestrel_ingest.adapters.ca_leginfo import live, mirror
from kestrel_ingest.adapters.ca_leginfo.pubinfo import TABLES, Row, read_zip
from kestrel_ingest.http import PoliteClient, live_user_agent


def fetch(out: Path, day: str | None) -> int:
    out.mkdir(parents=True, exist_ok=True)
    client = PoliteClient(live_user_agent())
    urls = [live.incremental_url(d) for d in live.DAYS]
    urls.append(f"{live.HOST}/pubinfo_daily_{day}.zip" if day else live.full_url(_now()))
    headers: dict[str, dict[str, str | int | None]] = {}
    for url in urls:
        resp = client.get(url)
        name = url.rsplit("/", 1)[1]
        print(
            f"{name}: HTTP {resp.status}, {len(resp.body)} bytes, {resp.etag} {resp.last_modified}"
        )
        if resp.status != 200:
            continue
        (out / name).write_bytes(resp.body)
        headers[url] = {
            "etag": resp.etag,
            "last_modified": resp.last_modified,
            "bytes": len(resp.body),
            "sha256": hashlib.sha256(resp.body).hexdigest(),
        }
    (out / "headers.json").write_text(json.dumps(headers, indent=1, sort_keys=True) + "\n")
    first = headers.get(urls[0])
    if first:
        again = client.get(
            urls[0], etag=str(first["etag"] or ""), last_modified=str(first["last_modified"] or "")
        )
        print(f"conditional GET of {urls[0]}: HTTP {again.status}, {len(again.body)} bytes")
    return 0


def _now() -> datetime:
    return datetime.now(UTC)


def cut_tables(tables: dict[str, list[Row]], bills: set[str]) -> dict[str, list[Row]]:
    """The named bills' rows and the lookup rows they use."""
    out: dict[str, list[Row]] = {}
    years = {b[:8] for b in bills}
    for table, rows in tables.items():
        if table == "BILL_VERSION_AUTHORS_TBL":
            keep = [r for r in rows if mirror.bill_of_version(str(r["bill_version_id"])) in bills]
        elif table in ("BILL_MOTION_TBL", "COMMITTEE_AGENDA_TBL", "LOCATION_CODE_TBL"):
            continue
        else:
            keep = [r for r in rows if r.get("bill_id") in bills]
        out[table] = keep
    motions = {
        str(r["motion_id"]) for r in out.get("BILL_SUMMARY_VOTE_TBL", []) if r.get("motion_id")
    }
    days = {
        mirror.agenda_key(r["location_code"], r["hearing_date"])
        for r in out.get("COMMITTEE_HEARING_TBL", [])
    }
    if "BILL_MOTION_TBL" in tables:
        out["BILL_MOTION_TBL"] = [r for r in tables["BILL_MOTION_TBL"] if r["motion_id"] in motions]
    if "LOCATION_CODE_TBL" in tables:
        out["LOCATION_CODE_TBL"] = [
            r for r in tables["LOCATION_CODE_TBL"] if r["session_year"] in years
        ]
    if "COMMITTEE_AGENDA_TBL" in tables:
        agenda = tables["COMMITTEE_AGENDA_TBL"]
        # A full dump: the agendas the hearings use. An incremental: every agenda row it holds.
        if "BILL_TBL" in tables and len(tables["BILL_TBL"]) > 1000:
            agenda = [
                r
                for r in agenda
                if mirror.agenda_key(r["committee_code"], r["agenda_date"]) in days
            ]
        out["COMMITTEE_AGENDA_TBL"] = agenda
    return {t: rows for t, rows in out.items() if rows or t in tables}


def _field(value: str | None, bare: bool) -> str:
    if value is None:
        return "NULL"
    if bare:
        return value
    return "`" + value.replace("\\", "\\\\") + "`"


# Columns the Legislature writes bare (numbers and dates); every other value is in backticks.
_BARE = {
    "measure_num",
    "trans_update",
    "days_31st_in_print",
    "bill_history_id",
    "action_date",
    "trans_update_dt",
    "action_sequence",
    "version_num",
    "bill_version_action_date",
    "bill_xml",
    "vote_date_time",
    "vote_date_seq",
    "motion_id",
    "ayes",
    "noes",
    "abstain",
    "session_date",
    "member_order",
    "committee_nr",
    "hearing_date",
    "trans_update_date",
    "agenda_date",
}


def write_dat(table: str, rows: list[Row]) -> bytes:
    lines = ["\t".join(_field(r[c], c in _BARE) for c in TABLES[table]) for r in rows]
    return ("\n".join(lines) + ("\n" if lines else "")).encode()


def write_zip(tables: dict[str, list[Row]], lobs: dict[str, bytes] | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for table in TABLES:
            if table in tables:
                _write(z, f"{table}.dat", write_dat(table, tables[table]))
        for name in sorted(lobs or {}):
            _write(z, name, (lobs or {})[name])
    return buf.getvalue()


def _write(z: zipfile.ZipFile, name: str, body: bytes) -> None:
    info = zipfile.ZipInfo(name, date_time=(2026, 11, 26, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    z.writestr(info, body, compresslevel=9)


def version_lobs(body: bytes, tables: dict[str, list[Row]]) -> dict[str, bytes]:
    """The bill XML files the version rows name, from the zip they were cut from."""
    with zipfile.ZipFile(io.BytesIO(body)) as z:
        names = {n.upper(): n for n in z.namelist()}
        out: dict[str, bytes] = {}
        for row in tables.get("BILL_VERSION_TBL", ()):
            name = names.get(str(row.get("bill_xml") or "").upper())
            if name is not None:
                out[name] = z.read(name)
    return out


def cut(src: Path, out: Path, bills: set[str]) -> int:
    out.mkdir(parents=True, exist_ok=True)
    headers = json.loads((src / "headers.json").read_text())
    manifest: dict[str, dict[str, object]] = {}
    for url, h in sorted(headers.items()):
        name = url.rsplit("/", 1)[1]
        body = (src / name).read_bytes()
        tables = cut_tables(read_zip(body), bills)
        cut_body = write_zip(tables, version_lobs(body, tables))
        (out / name).write_bytes(cut_body)
        manifest[name] = {**h, "url": url, "cut_bytes": len(cut_body)}
        print(f"{name}: {len(body)} bytes as downloaded, {len(cut_body)} cut")
    manifest_text = json.dumps(
        {"bills": sorted(bills), "files": manifest}, indent=1, sort_keys=True
    )
    (out / "manifest.json").write_text(manifest_text + "\n")
    return 0


def add_lobs(src: Path, out: Path) -> int:
    manifest = json.loads((out / "manifest.json").read_text())
    for name, entry in sorted(manifest["files"].items()):
        tables = read_zip((out / name).read_bytes())
        if not tables.get("BILL_VERSION_TBL"):
            continue
        lobs = version_lobs((src / name).read_bytes(), tables)
        cut_body = write_zip(tables, lobs)
        (out / name).write_bytes(cut_body)
        entry["cut_bytes"] = len(cut_body)
        print(f"{name}: {len(lobs)} bill XML files, {len(cut_body)} bytes cut")
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[0] == "fetch":
        return fetch(Path(argv[1]), argv[2] if len(argv) > 2 else None)
    if len(argv) >= 4 and argv[0] == "cut":
        return cut(Path(argv[1]), Path(argv[2]), set(argv[3:]))
    if len(argv) == 3 and argv[0] == "lobs":
        return add_lobs(Path(argv[1]), Path(argv[2]))
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
