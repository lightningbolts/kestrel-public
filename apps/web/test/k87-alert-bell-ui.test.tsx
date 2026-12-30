// K-87 alert bell, the component (decision 0132): the badge and its accessible name come with the
// page, the list is read only when the panel opens, and the badge is navy, never red or blue.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { siteCss } from "./k377-css";

const calls = { load: 0, read: 0, all: 0 };
vi.mock("@/lib/inboxClient", () => ({
  fetchInbox: async () => {
    calls.load++;
    return { items: [], unread: 0 };
  },
  postMarkRead: async () => {
    calls.read++;
    return 0;
  },
  postMarkAllRead: async () => {
    calls.all++;
    return 0;
  },
}));
vi.mock("next/navigation", () => ({ usePathname: () => "/w/x", useRouter: () => ({ push: () => undefined }) }));
const { AlertBell } = await import("@/components/AlertBell");
const { AccountBar } = await import("@/components/AccountBar");
const { badgeText, bellLabel, BELL_COPY } = await import("@/lib/inboxKinds");

const WEB = join(__dirname, "..");
const read = (path: string) => readFileSync(join(WEB, path), "utf8");

beforeEach(() => {
  calls.load = calls.read = calls.all = 0;
});

describe("the bell button", () => {
  it("names the unread count and shows it as a badge, up to 9+", () => {
    expect([0, 1, 3, 9, 10, 25].map(bellLabel)).toEqual([
      "Alerts",
      "Alerts, 1 unread",
      "Alerts, 3 unread",
      "Alerts, 9 unread",
      "Alerts, more than 9 unread",
      "Alerts, more than 9 unread",
    ]);
    expect([0, 3, 9, 10].map(badgeText)).toEqual([null, "3", "9", "9+"]);
    const html = renderToStaticMarkup(<AlertBell unread={3} />);
    expect(html).toContain('aria-label="Alerts, 3 unread"');
    expect(html).toContain('<span class="bell-count" aria-hidden="true">3</span>');
    expect(renderToStaticMarkup(<AlertBell unread={0} />)).not.toContain("bell-count");
  });

  // K-434 (decision 0492) changed when the list is read: ahead of the first open (idle, hover, focus)
  // into a per-user cache, so the panel needs no loading state. The page render still reads and
  // marks nothing, and opening still marks nothing read.
  it("reads and marks nothing while the page renders, and opening marks nothing read", () => {
    const html = renderToStaticMarkup(<AlertBell unread={12} />);
    expect(html).toContain('aria-expanded="false"');
    expect(html).not.toContain("bell-panel");
    expect(calls).toEqual({ load: 0, read: 0, all: 0 });
    // The list is read through one function, which the open handler calls.
    const src = read("components/AlertBell.tsx");
    const refresh = src.slice(src.indexOf("const refresh = useCallback("), src.indexOf("// Read the list ahead"));
    expect(refresh).toContain("fetchInbox");
    expect(src.slice(src.indexOf("function toggle()"), src.indexOf("function setRead("))).toContain("refresh(true)");
    // Opening marks nothing read: the read actions run from a row click and the button only.
    expect(src.slice(src.indexOf("function toggle()"), src.indexOf("function setRead("))).not.toMatch(/postMark/);
    expect(refresh).not.toMatch(/postMark/);
  });

  it("sits in the account bar, left of Sign out, when the page passes a count", () => {
    const html = renderToStaticMarkup(<AccountBar unread={2} />);
    expect(html.indexOf("bell-button")).toBeGreaterThan(-1);
    expect(html.indexOf("bell-button")).toBeLessThan(html.indexOf("Sign out"));
    expect(renderToStaticMarkup(<AccountBar />)).not.toContain("bell-button");
  });
});

describe("colors and copy", () => {
  it("draws the badge in navy, with no red, blue, or highlight yellow", () => {
    const css = siteCss();
    // The badge keeps the navy count. The highlight yellow is now only for an alert newer than the
    // last bell open (K-600, audit W24), never for the count itself.
    const badge = css.split("\n").filter((l) => /^\s*\.bell-count\b/.test(l)).join("\n");
    expect(badge).toMatch(/\.bell-count \{[^}]*background: var\(--navy\)/);
    expect(badge).not.toMatch(/--(dem|rep|hl|bad)\b/);
    // The new mark is the yellow dot before the date (K-626, decision 0650), not a filled row.
    expect(css).toMatch(/\.dot \{[^}]*background: var\(--hl\)/);
  });

  it("uses the Gemini Neon strings", () => {
    expect(BELL_COPY.empty).toBe("No alerts yet. In Kestrel, alerts are set under Your alerts in each workspace.");
    expect(BELL_COPY.markAll).toBe("Mark all read");
  });
});
