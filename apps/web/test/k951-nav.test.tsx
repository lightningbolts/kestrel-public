// K-951: Topic comparison sits under the dashboard's address but has its own link in the side menu,
// so on that page only its own link is marked as the current one.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

const at = vi.hoisted(() => ({ path: "" }));
vi.mock("next/navigation", () => ({ usePathname: () => at.path }));
const { NavLink } = await import("@/components/NavLink");

const dashboard = (path: string) => {
  at.path = path;
  return renderToStaticMarkup(
    <NavLink href="/w/a/insights" except="/w/a/insights/topics">
      Dashboard
    </NavLink>,
  ).includes('aria-current="page"');
};

describe("the dashboard link in the workspace menu", () => {
  it("is current on the dashboard and its other pages, and not on topic comparison", () => {
    expect(dashboard("/w/a/insights")).toBe(true);
    expect(dashboard("/w/a/insights/bills")).toBe(true);
    expect(dashboard("/w/a/insights/topics")).toBe(false);
  });
});
