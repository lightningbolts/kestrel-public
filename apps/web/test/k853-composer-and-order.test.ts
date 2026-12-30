import { readFileSync } from "node:fs";
import { expect, it } from "vitest";
import { threadOrder } from "@/lib/assistant/client/history";

const css = readFileSync("app/styles/controls.css", "utf8");

it("lets answers scroll right up to the composer", () => {
  expect(css).toMatch(/\.ask-main:not\(\[data-empty\]\) \.ask-drawer-foot \{ margin-top: -36px; z-index: 1; pointer-events: none; \}/);
  expect(css).toMatch(/\.ask-main:not\(\[data-empty\]\) \.ask-drawer-foot > \* \{ pointer-events: auto; \}/);
});

it("keeps the picker and Send on the bottom row at Send's height", () => {
  expect(css).toMatch(/\.ask-composer \{ --ask-ctl: 32px;[^}]*align-items: flex-end; \}/);
  expect(css).toMatch(/\.ask-composer > :is\(\.ask-model, \.ask-send\) \{ margin-bottom: calc\(\(var\(--control-h\) - var\(--ask-ctl\)\) \/ 2\); \}/);
  expect(css).toMatch(/@media \(max-width: 900px\) \{\s*\.ask-composer \{ --ask-ctl: 44px; \}/);
});

it("orders every chat row pinned first, then newest, including one opened from a link", () => {
  const rows = [
    { id: "old", title: "Who is Chris Corry?", updatedAt: "2026-12-12T21:24:00Z", messageCount: 2, workspaceId: null, pinned: false },
    { id: "new", title: "who sponsored it?", updatedAt: "2026-12-14T02:43:07Z", messageCount: 2, workspaceId: null, pinned: false },
    { id: "live", title: "Running", updatedAt: "￿", messageCount: 2, workspaceId: null, pinned: false },
    { id: "pin", title: "Pinned", updatedAt: "2026-12-01T00:00:00Z", messageCount: 2, workspaceId: null, pinned: true },
  ];
  expect(rows.sort(threadOrder).map((r) => r.id)).toEqual(["pin", "live", "new", "old"]);
  expect(readFileSync("components/assistant/Drawer.tsx", "utf8")).toMatch(/\]\.sort\(threadOrder\);/);
});

it("puts an unsaved failed chat after the saved ones, and a running one first (K-854)", () => {
  expect(readFileSync("components/assistant/Drawer.tsx", "utf8"))
    .toContain('updatedAt: live.turns.at(-1)?.asOf ?? (live.turns.at(-1)?.running ? "\\uffff" : ""),');
  const rows = [
    { id: "failed", title: "Who is lobbying", updatedAt: "", messageCount: 2, workspaceId: null, pinned: false },
    { id: "saved", title: "who sponsored it?", updatedAt: "2026-12-14T02:43:07Z", messageCount: 2, workspaceId: null, pinned: false },
    { id: "running", title: "Now", updatedAt: "\uffff", messageCount: 2, workspaceId: null, pinned: false },
  ];
  expect(rows.sort(threadOrder).map((r) => r.id)).toEqual(["running", "saved", "failed"]);
});
