import { afterEach, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { WorkspaceHint } from "@/components/WorkspaceHint";

// Exercise the hydration effect and the rendered button without a DOM.
let visible: string | null = null;
vi.mock("react", async original => ({
  ...await original<typeof import("react")>(),
  useEffect: (effect: () => void) => effect(),
  useState: () => [visible, (value: string | null) => { visible = value; }],
}));
vi.mock("next/link", () => ({ default: "a" }));
afterEach(() => vi.unstubAllGlobals());

it("dismisses only this hint and keeps its dismissal across visits", () => {
  const store = new Map();
  vi.stubGlobal("localStorage", { getItem: (k: string) => store.get(k), setItem: (k: string, v: string) => store.set(k, v) });
  const visit = (hasAlerts: boolean, userId = "me") => {
    const props = { userId, workspaceId: "ws", slug: "acme", tracked: 3, hasAlerts, hasPositions: false };
    WorkspaceHint(props);
    return WorkspaceHint(props);
  };
  const first = visit(false)!;
  expect(renderToStaticMarkup(first)).toContain("/w/acme/settings/alerts");
  first.props.children[1].props.onClick();
  expect(store.get("me:ws:alerts:v1")).toBe("1");
  expect(visit(false)).toBeNull();
  expect(visit(false, "other")).not.toBeNull();
  const next = renderToStaticMarkup(visit(true));
  expect(next).toContain("/w/acme?view=table");
  expect(next).not.toContain("settings/alerts");
  expect(next).not.toContain("hl");
});
