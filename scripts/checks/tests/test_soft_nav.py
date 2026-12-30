from pathlib import Path

from scripts.checks import soft_nav

C = "apps/web/components/X.tsx"


def test_flags_page_loads() -> None:
    source = "\n".join(
        [
            "window.location.assign(href);",
            "location.replace('/a');",
            "window.location.href = next;",
            "window.location = '/b';",
            "document.location = '/c';",
        ]
    )
    assert [v.line for v in soft_nav.scan_text(C, source)] == [1, 2, 3, 4, 5]


def test_allows_reads_and_comparisons() -> None:
    source = "\n".join(
        [
            "const here = window.location.href;",
            "if (window.location.href === u) go();",
            "const path = window.location.pathname + window.location.search;",
            "const location = useLocation();",
            "router.push(href);",
        ]
    )
    assert soft_nav.scan_text(C, source) == []


def test_allowlist_has_reasons() -> None:
    for path, why in soft_nav.ALLOWED_LOADS.items():
        assert why.strip(), path
        assert soft_nav.scan_text(path, "window.location.assign(next);") == []


def test_flags_raw_anchor_beside_view_switches() -> None:
    source = (
        '<Link href="/bills" scroll={false}>All</Link>\n'
        '<a className="k" href="/people">People</a>\n'
    )
    found = soft_nav.scan_text(C, source)
    assert [v.line for v in found] == [2]
    template = '<Link scroll={false} href="/x" />\n<a href={`/bills/${id}`}>B</a>'
    assert soft_nav.scan_text(C, template)
    assert soft_nav.scan_text(C, '<a data-keep-scroll="" href="/bills?x=1">B</a>')


def test_allows_raw_anchors_elsewhere() -> None:
    # No view switch in the file; or the anchor is a fragment, another host, or a variable.
    assert soft_nav.scan_text(C, '<a href="/people">People</a>') == []
    switch = '<Link href="/x" scroll={false} />\n'
    anchors = [
        '<a href="#bills">B</a>',
        '<a href="//cdn.test/x">C</a>',
        "<a href={chosen.href}>D</a>",
    ]
    for anchor in anchors:
        assert soft_nav.scan_text(C, switch + anchor) == [], anchor


def test_skips_tests_and_other_folders() -> None:
    assert soft_nav.wanted("apps/web/components/SeatKeys.tsx")
    assert soft_nav.wanted("apps/web/app/(public)/bills/page.tsx")
    assert soft_nav.wanted("apps/web/lib/softNav.ts")
    assert not soft_nav.wanted("apps/web/test/k644-keep-scroll.test.tsx")
    assert not soft_nav.wanted("apps/web/worker.ts")
    assert not soft_nav.wanted("services/ingest/x.py")


def test_repo_passes() -> None:
    repo = Path(__file__).resolve().parents[3]
    assert soft_nav.scan_repo(repo) == []
