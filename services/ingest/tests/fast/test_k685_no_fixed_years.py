"""K-685: no ingest code may name a year in a string literal (decision 0679).

The statute guard (K-684, `test_k684_no_fixed_editions.py`) covers `kestrel_ingest/statutes/`;
this one covers everything else. A year written into code goes stale on its own: on 2026-12-09
three Washington entry points defaulted to the 2025-26 biennium and the Nevada and Georgia
executive-order lists read only their 2026 pages. A year has to come from the source or today's
date. A literal that must stay goes in `ALLOWED` with its reason. Not checked: docstrings and
comments, fixture recorders (`*record*.py`, which record one dated payload once, rule 14), and
XML namespace URIs.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[2] / "src" / "kestrel_ingest"
SKIP_DIRS = ("statutes",)  # covered by test_k684_no_fixed_editions.py
YEAR = re.compile(r"(?<!\d)(19[89]\d|20\d\d)(?!\d)")
NAMESPACE = re.compile(
    r"https?://(?:www\.w3\.org/|schemas\.openxmlformats\.org/|s3\.amazonaws\.com/doc/)\S*"
)

# "<file relative to kestrel_ingest/>:<owner>" -> why a fixed year is safe there. The owner is the
# module-level name a literal is assigned to, or the function it sits in.
ALLOWED = {
    # Floors: where a backfill starts. History does not move.
    "adapters/in_iga/hearings.py:BACKFILL_SESSIONS": "past sessions the backfill reads",
    "adapters/ks_kslegislature/hearings.py:FIRST_BIENNIUM": "first biennium the backfill reads",
    "adapters/mn_legislature/hearings_backfill.py:SINCE": "first date the backfill reads",
    "adapters/nv_nelis/hearings_backfill.py:_slugs": "the session before the first live one",
    # Official dates checked by hand; later sessions get dates from the source's own loader.
    "adapters/fl_flhouse/live.py:FL_REGULAR_SESSIONS": "constitutional session dates, by year",
    "adapters/ut_legislature/parse.py:GENERAL_SESSIONS": "official dates; Open States lags",
    "adapters/pr_sutra/reference.py:CUATRIENIOS": "official term dates, by cuatrienio",
    "pipeline/reference.py:WA_REGULAR_SESSIONS": "dates the next session before sessions.py runs",
    "adapters/wa_wslws/sessions.py:SESSION_DATES_URL": "an opaque media address; no pattern",
    # The 2020 decennial census: fixed until the 2030 one.
    "backfill/sources.py:CENSUS_CD": "the 2020 decennial census",
    "backfill/sources.py:CENSUS_PL": "the 2020 decennial census",
    "backfill/sources.py:census_pl_zip_urls": "the 2020 decennial census",
    "backfill/sources.py:census_cd_zip_urls": "the 2020 decennial census",
    "districts/blocks.py:GEO_MEMBER": "the 2020 decennial census",
    "districts/population.py:GEO_MEMBER": "the 2020 decennial census",
    "districts/estimates.py:parse_vintage": "the 2020 estimates base column",
    # A pinned vintage: a new one changes every district's numbers and is loaded deliberately.
    "districts/estimates.py:POPEST": "pinned population-estimates vintage",
    "districts/estimates.py:COUNTIES": "pinned population-estimates vintage",
    "districts/estimates.py:SUBCOUNTIES": "pinned population-estimates vintage",
    "districts/estimates.py:PUERTO_RICO": "pinned population-estimates vintage",
    # A publisher's file name that keeps its year as the file is rewritten.
    "lobbying/states/kentucky.py:COSTS_FILE": "the Commission's name for its current file",
    # Not years.
    "adapters/nm_nmlegis/endpoints.py:list_form": "results per page",
    "districts/tiger.py:read_zip": "the NAD 1983 datum's name",
    "text/lengths.py:INSTRUCTIONS": "a cite, 42 U.S.C. 1983",
    "pipeline/reference.py:WA_CIVIC_LINKS": "VoteWA's own page names (OLVR2024, portal2023)",
    "adapters/wa_wslws/replay.py:BIENNIUM": "replays the recorded 2025-26 fixtures",
    # Help text examples.
    "adapters/or_olis/live.py:main": "an example in --help",
    "adapters/ut_legislature/live.py:main": "an example in --help",
    "fiscal/live.py:main": "an example in --help",
}


def _owners(tree: ast.Module) -> dict[int, str]:
    """Each node's owner: its module-level assignment's name, else its outermost function."""
    found: dict[int, str] = {}
    for top in tree.body:
        name = None
        if isinstance(top, (ast.Assign, ast.AnnAssign)):
            targets = top.targets if isinstance(top, ast.Assign) else [top.target]
            names = [t.id for t in targets if isinstance(t, ast.Name)]
            name = names[0] if names else None
        elif isinstance(top, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            name = top.name
        if name:
            for node in ast.walk(top):
                found[id(node)] = name
    return found


def _docstrings(tree: ast.AST) -> set[int]:
    found: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            first = node.body[0] if node.body else None
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                found.add(id(first.value))
    return found


def years_in(text: str) -> list[str]:
    text = NAMESPACE.sub("", re.sub(r"\\u[0-9a-fA-F]{4}", "", text))
    return YEAR.findall(text)


def fixed_years() -> dict[str, str]:
    found: dict[str, str] = {}
    for path in sorted(PACKAGE.rglob("*.py")):
        rel = path.relative_to(PACKAGE)
        if rel.parts[0] in SKIP_DIRS:
            continue
        tree = ast.parse(path.read_text())
        if "record" in path.stem and (ast.get_docstring(tree) or "").startswith("Record "):
            continue  # a fixture recorder: one dated payload, recorded once (rule 14)
        docs = _docstrings(tree)
        owners = _owners(tree)
        for node in ast.walk(tree):
            if id(node) in docs or not isinstance(node, ast.Constant):
                continue
            if not isinstance(node.value, str) or not years_in(node.value):
                continue
            key = f"{rel.as_posix()}:{owners.get(id(node), f'line {node.lineno}')}"
            found.setdefault(key, node.value[:80])
    return found


def test_no_ingest_code_names_a_year() -> None:
    unexpected = {k: v for k, v in fixed_years().items() if k not in ALLOWED}
    assert unexpected == {}


def test_every_allowance_is_still_used() -> None:
    assert sorted(set(ALLOWED) - set(fixed_years())) == []


def test_the_check_sees_a_fixed_year() -> None:
    assert years_in('"https://example.gov/orders/2026"') == ["2026"]
    assert years_in('"{http://www.w3.org/2001/XMLSchema}"') == []
    assert years_in(r"'[–-]'") == []
