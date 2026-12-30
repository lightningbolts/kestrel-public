from pathlib import Path

from scripts.checks import public_routes


def test_lists_marked_routes_only(tmp_path: Path) -> None:
    app = tmp_path / "apps/web/app"
    (app / "health").mkdir(parents=True)
    (app / "health/page.tsx").write_text("export default route.public(function P() {});")
    (app / "(site)/bills").mkdir(parents=True)
    (app / "(site)/bills/page.tsx").write_text("export default route.public(Page);")
    (app / "w/[ws]").mkdir(parents=True)
    (app / "w/[ws]/page.tsx").write_text("export default function Page() {}")
    found = public_routes.public_routes(tmp_path)
    assert found == [
        "/bills (apps/web/app/(site)/bills/page.tsx)",
        "/health (apps/web/app/health/page.tsx)",
    ]
