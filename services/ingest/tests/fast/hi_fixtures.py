"""The recorded Hawaii pages, and the earlier states the tests build from them (K-145).

Every page in tests/fixtures/hi_capitol/ was recorded once from data.capitol.hawaii.gov
(`python -m kestrel_ingest.adapters.hi_capitol.record`, manifest.json). The site keeps no
history, so an earlier state is made from the recorded one, never recorded:

* `report(...)`: a recorded status report cut to the test's measures (the real ones list about
  4,000), with its "N records returned" line set to match, and a row's status line optionally
  set back to an earlier one.
* `page_before(...)`: a recorded measure page with its newest status rows taken out, as the
  page stood before those actions were entered.
"""

from __future__ import annotations

import gzip
import re
from pathlib import Path

from kestrel_ingest.adapters.hi_capitol import endpoints
from kestrel_ingest.adapters.hi_capitol.parse import clean

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "hi_capitol"
YEAR = 2026

_DATA_ROW = re.compile(r'<tr(?: bgcolor="[^"]*")?>\s*<td width="25">.*?</tr>', re.S)
_ROW_KEY = re.compile(r"billtype=([A-Z]+)&amp;billnumber=(\d+)")
_STATUS_ROW = re.compile(r'<tr(?: bgcolor="[^"]*")?>\s*<td class="date-label">.*?</tr>', re.S)
_CELLS = re.compile(
    r'<td class="date-label"><font color="Black">(.*?)</font></td>'
    r'<td align="center"><font color="Black">(.*?)</font></td><td><font color="Black">(.*?)</font>',
    re.S,
)

Line = tuple[str, str, str]  # (chamber, date as printed, status text)


def read(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.html.gz").read_bytes())


def measure_page(key: str) -> bytes:
    return read(f"measure-{key}")


def report(measure_type: str, keys: list[str], earlier: dict[str, Line] | None = None) -> bytes:
    """The recorded report of `measure_type` holding only `keys`, with each row in `earlier`
    showing that status line instead of its recorded one."""
    earlier = earlier or {}
    text = read(f"report-{measure_type.lower()}").decode()
    kept = 0

    def keep(m: re.Match[str]) -> str:
        nonlocal kept
        key = "".join(_ROW_KEY.search(m[0]).groups())  # type: ignore[union-attr]
        if key not in keys:
            return ""
        kept += 1
        row = m[0]
        if key in earlier:
            chamber, on, status = earlier[key]
            row = re.sub(r'(Label3_\d+"><font size="1">).*?(</font>)', rf"\g<1>{chamber}\2", row)
            row = re.sub(r'(Label5_\d+"><u><font size="1">).*?(</font>)', rf"\g<1>{on}\2", row)
            row = re.sub(
                r'(Label4_\d+"><font size="1">).*?(</font>)',
                lambda s: s[1] + status + s[2],
                row,
                flags=re.S,
            )
        return row

    text = _DATA_ROW.sub(keep, text)
    assert kept == len(keys), f"{measure_type}: {kept} of {keys} found"
    return re.sub(r"\d+ records returned", f"{kept} records returned", text).encode()


def page_before(key: str, drop: int) -> tuple[bytes, Line]:
    """The recorded page of `key` without its `drop` newest status rows, and the status line
    the report showed for it then (its newest remaining row)."""
    text = measure_page(key).decode()
    rows = list(_STATUS_ROW.finditer(text))
    assert len(rows) > drop
    for m in reversed(rows[:drop]):
        text = text[: m.start()] + text[m.end() :]
    cells = _CELLS.search(rows[drop][0])
    assert cells is not None
    return text.encode(), (clean(cells[2]), clean(cells[1]), cells[3])


def reports(keys: list[str], earlier: dict[str, Line] | None = None) -> dict[str, bytes]:
    """All six report URLs for these measure keys ('SB99'), keyed by URL."""
    out = {}
    for t in endpoints.MEASURE_TYPES:
        mine = [k for k in keys if re.match(rf"^{t}\d+$", k)]
        out[endpoints.status_report(YEAR, t)] = report(t, mine, earlier)
    return out


def measure_url(key: str) -> str:
    m = re.match(r"^([A-Z]+)(\d+)$", key)
    assert m is not None
    return endpoints.measure(YEAR, m[1], int(m[2]))
