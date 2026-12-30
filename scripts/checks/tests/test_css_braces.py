from pathlib import Path

from scripts.checks.css_braces import check_repo, check_text

REPO = Path(__file__).resolve().parents[3]


def messages(css: str) -> list[str]:
    return [p.message for p in check_text("a.css", css)]


def test_balanced_sheet_passes() -> None:
    css = """
    :root { --a: #fff; }
    @media (max-width: 640px) { .a { color: red; } .b { margin: 0; } }
    @keyframes drop { from { opacity: 0; } to { opacity: 1; } }
    .c::before { content: "{"; } /* a } in a comment */
    .d { background: url('x}.svg'); }
    """
    assert messages(css) == []


def test_missing_close_on_media_is_caught() -> None:
    css = """
    @media (max-width: 900px) {
      .a { color: red; }
    .b { color: blue; }
    @media (max-width: 640px) { .c { margin: 0; } }
    """
    found = messages(css)
    assert any("sits inside `@media (max-width: 900px)`" in m for m in found)
    assert any("is never closed" in m for m in found)


def test_missing_close_on_rule_is_caught() -> None:
    found = check_text("a.css", ".a { color: red;\n.b { color: blue; }\n")
    assert found[0].line == 2
    assert "opens inside the rule `.a`" in found[0].message


def test_extra_close_is_caught() -> None:
    assert messages(".a { color: red; } }") == ["`}` closes no open block"]


def test_the_web_stylesheet_passes() -> None:
    assert check_repo(REPO, ["apps/web/app/globals.css"]) == []
