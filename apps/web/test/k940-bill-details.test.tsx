// K-940 item 6 (decision 0841): a "Hearing details to reference" block on a bill page with an
// upcoming hearing (room, time, sign-in link, bill number, position), and the quiet "Pick up
// where you left off" link to the last list or bill kept in this browser.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { HearingDetails } from "@/components/HearingDetails";
import { PickUpLink } from "@/components/PickUpLink";
import { PICK_UP_KEY, pagePickUp, parsePickUpPath, readPickUp, writePickUp } from "@/lib/pickUp";

const src = (...p: string[]) => readFileSync(join(__dirname, "..", ...p), "utf8");
const HEARING = {
  day: "2027-01-12",
  time: "10:00 AM PST",
  location: "House Hearing Room A, Olympia",
  committeeName: "Housing",
  chamberName: "House",
  status: "scheduled",
  adapter: "wa-legislature",
  asOf: new Date("2026-12-21T18:00:00Z"),
};

describe("the hearing details block", () => {
  it("shows the room, time, bill number, workspace position, sign-in link, and its source", () => {
    const html = renderToStaticMarkup(
      <HearingDetails
        hearing={HEARING}
        billIdentifier="HB 1234"
        signupUrl="https://app.leg.wa.gov/CSI/SignIn?hearing=abc"
        positions={[
          { holder: "Acme", grade: "support" },
          { holder: "Northwind", grade: "oppose" },
        ]}
        timeZone="America/Los_Angeles"
      />,
    );
    expect(html).toContain("Hearing details to reference");
    expect(html).toContain("Housing, House, Tuesday, Jan 12, 2027, 10:00 AM PST");
    expect(html).toContain("House Hearing Room A, Olympia");
    expect(html).toContain("<dd>HB 1234</dd>");
    expect(html).toContain("Acme: Support");
    expect(html).toContain("Northwind: Oppose");
    expect(html).toContain('href="https://app.leg.wa.gov/CSI/SignIn?hearing=abc"');
    expect(html).toContain("Sign up to testify on the official page");
    expect(html).toContain("As of Dec 21, 2026");
  });
  it("says plainly when a room, sign-in link, or position is missing, and shows no position on the public page", () => {
    const html = renderToStaticMarkup(
      <HearingDetails
        hearing={{ ...HEARING, location: null, status: "changed" }}
        billIdentifier="HB 1"
        signupUrl={null}
        hasSignupLink={false}
        timeZone="America/Los_Angeles"
      />,
    );
    expect(html).toContain("Room not posted");
    expect(html).toContain("The schedule changed.");
    expect(html).toContain("No official sign-in link is on file for this legislature yet.");
    expect(html).not.toContain("<dt>Position</dt>");
    // A hearing with no committee names the chamber once.
    const chamberOnly = renderToStaticMarkup(
      <HearingDetails
        hearing={{ ...HEARING, committeeName: null, chamberName: "House" }}
        billIdentifier="HB 1"
        signupUrl={null}
        timeZone="America/Los_Angeles"
      />,
    );
    expect(chamberOnly).toContain("<dd>House, Tuesday, Jan 12, 2027, 10:00 AM PST</dd>");
    expect(chamberOnly).not.toContain("House, House");
    const none = renderToStaticMarkup(
      <HearingDetails hearing={HEARING} billIdentifier="HB 1" signupUrl={null} positions={[]} timeZone="America/Los_Angeles" />,
    );
    expect(none).toContain("<dt>Position</dt>");
    expect(none).toContain("No position set.");
    expect(none).toContain("The official sign-in page is not posted for this hearing yet.");
  });
  it("is drawn on both bill pages, with positions only in the workspace", () => {
    const pub = src("app", "(public)", "bills", "[state]", "[session]", "[id]", "page.tsx");
    expect(pub).toContain("<HearingDetails");
    expect(pub).not.toContain("positions={data.positions");
    const ws = src("app", "w", "[ws]", "bills", "[id]", "page.tsx");
    expect(ws).toContain("<HearingDetails");
    expect(ws).toContain("positions={data.positions");
    expect(ws).toContain('holder: p.clientName ?? "This workspace", grade: p.grade');
  });
});

describe("pick up where you left off", () => {
  const LIST = "/w/acme/lists/00000000-0000-4000-8000-000000000001";
  const WS_BILL = "/w/acme/bills/00000000-0000-4000-8000-000000000002";
  const PUB_BILL = "/bills/wa/2025-2026/hb-1200";

  it("keeps only a public bill address in the browser store, never a path off the site or a workspace path", () => {
    expect(parsePickUpPath(PUB_BILL)).toBe("bill");
    for (const bad of [
      "/",
      "/bills",
      LIST,
      WS_BILL,
      "/w/acme",
      "/w/acme/lists/not-a-uuid",
      "/w/Bad_Slug/lists/00000000-0000-4000-8000-000000000001",
      "/w/acme/bills/123",
      "/bills/wa/2025-2026/not-a-bill",
      "//evil.test/bills/wa/2025-2026/hb-1",
      "https://evil.test/bills/wa/2025-2026/hb-1",
      "/w/acme/lists/../../evil",
    ]) {
      expect(parsePickUpPath(bad), bad).toBeNull();
    }
  });
  it("reads the bill number from a public bill page and nothing from a workspace page", () => {
    const doc = (found: Record<string, string>, title = "Page, Kestrel") => ({
      title,
      querySelector: (sel: string) => (sel in found ? { textContent: found[sel] } : null),
    });
    expect(pagePickUp(PUB_BILL, doc({ "main .head .bill-no": "HB 1200" }))).toEqual({ href: PUB_BILL, label: "HB 1200", kind: "bill" });
    expect(pagePickUp(WS_BILL, doc({ "main .head .bill-no": "HB 1200" }))).toBeNull();
    expect(pagePickUp(LIST, doc({ "main .head h1": "Housing" }))).toBeNull();
    expect(pagePickUp("/", doc({}))).toBeNull();
  });
  it("records no not-found or error page, and drops a stored entry that is not a bill number", () => {
    const doc = (found: Record<string, string>, title = "Page, Kestrel") => ({
      title,
      querySelector: (sel: string) => (sel in found ? { textContent: found[sel] } : null),
    });
    const notFound = { title: "Page not found", querySelector: (sel: string) => (sel === "main .head h1" ? { textContent: "Page not found" } : null) };
    expect(pagePickUp(PUB_BILL, notFound)).toBeNull();
    const errored = { title: "Something went wrong", querySelector: (sel: string) => (sel === "main .head h1" ? { textContent: "Page not found" } : null) };
    expect(pagePickUp(PUB_BILL, errored)).toBeNull();
    // A bill number from another bill's page, or no number at all, is not this bill.
    expect(pagePickUp(PUB_BILL, doc({ "main .head .bill-no": "HB 9999" }))).toBeNull();
    expect(pagePickUp(PUB_BILL, doc({ ".bill-no": "HB 1200", "main .head .bill-no": "HB 9999" }))).toBeNull();
    const rows = new Map<string, string>();
    const store = {
      getItem: (k: string) => rows.get(k) ?? null,
      setItem: (k: string, v: string) => void rows.set(k, v),
      removeItem: (k: string) => void rows.delete(k),
    };
    rows.set(PICK_UP_KEY, JSON.stringify({ href: PUB_BILL, label: "Page not found", kind: "bill" }));
    expect(readPickUp(store)).toBeNull();
    expect(rows.has(PICK_UP_KEY)).toBe(false);
    rows.set(PICK_UP_KEY, JSON.stringify({ href: PUB_BILL, label: "HB 9999", kind: "bill" }));
    expect(readPickUp(store)).toBeNull();
    expect(rows.has(PICK_UP_KEY)).toBe(false);
    writePickUp({ href: PUB_BILL, label: "Page not found", kind: "bill" }, store);
    expect(rows.has(PICK_UP_KEY)).toBe(false);
  });
  it("stores only a public bill in this browser, and drops a stored workspace address on read", () => {
    const rows = new Map<string, string>();
    const store = {
      getItem: (k: string) => rows.get(k) ?? null,
      setItem: (k: string, v: string) => void rows.set(k, v),
      removeItem: (k: string) => void rows.delete(k),
    };
    expect(readPickUp(store)).toBeNull();
    writePickUp(pagePickUp(PUB_BILL, { title: "", querySelector: () => ({ textContent: "HB 1200" }) })!, store);
    expect(readPickUp(store)).toEqual({ href: PUB_BILL, label: "HB 1200", kind: "bill" });
    // Workspace lists and workspace bills are never written to the browser store.
    writePickUp({ href: LIST, label: "Housing", kind: "list" }, store);
    writePickUp({ href: WS_BILL, label: "HB 1200", kind: "bill" }, store);
    expect(readPickUp(store)).toEqual({ href: PUB_BILL, label: "HB 1200", kind: "bill" });
    // A workspace address stored by an older version is dropped and removed on read.
    rows.set(PICK_UP_KEY, JSON.stringify({ href: LIST, label: "Housing", kind: "list" }));
    expect(readPickUp(store)).toBeNull();
    expect(rows.has(PICK_UP_KEY)).toBe(false);
    rows.set(PICK_UP_KEY, JSON.stringify({ href: WS_BILL, label: "HB 1200", kind: "bill" }));
    expect(readPickUp(store)).toBeNull();
    expect(rows.has(PICK_UP_KEY)).toBe(false);
    // A stored address outside the public bill shape, with a mismatched kind, or broken JSON is dropped too.
    rows.set(PICK_UP_KEY, JSON.stringify({ href: "https://evil.test/", label: "Evil", kind: "bill" }));
    expect(readPickUp(store)).toBeNull();
    expect(rows.has(PICK_UP_KEY)).toBe(false);
    rows.set(PICK_UP_KEY, JSON.stringify({ href: PUB_BILL, label: "HB 1", kind: "list" }));
    expect(readPickUp(store)).toBeNull();
    expect(rows.has(PICK_UP_KEY)).toBe(false);
    rows.set(PICK_UP_KEY, "not json");
    expect(readPickUp(store)).toBeNull();
    expect(rows.has(PICK_UP_KEY)).toBe(false);
    writePickUp({ href: "/not/a/page", label: "x", kind: "bill" }, store);
    expect(rows.get(PICK_UP_KEY) ?? "").not.toContain("/not/a/page");
  });
  it("draws nothing from the browser on the server, and workspace pages offer the reader's own last bill", () => {
    expect(renderToStaticMarkup(<PickUpLink />)).toBe("");
    const fromServer = renderToStaticMarkup(<PickUpLink server={{ href: WS_BILL, label: "HB 1200", kind: "bill" }} />);
    expect(fromServer).toContain(`href="${WS_BILL}"`);
    expect(fromServer).toContain("Pick up where you left off: HB 1200");
    expect(src("components", "SiteFooter.tsx")).toContain("<PickUpLink");
    const link = src("components", "PickUpLink.tsx");
    expect(link).toContain("Pick up where you left off:");
    expect(link).toContain("readPickUp");
    expect(src("lib", "pickUp.ts")).toContain('PICK_UP_KEY = "kestrel-pick-up"');
    const layout = src("app", "w", "[ws]", "layout.tsx");
    expect(layout).toContain("recentBills(tx, 1)");
    expect(layout).toContain("<PickUpProvider value={pickUp}>");
    expect(layout).toContain("<SiteFooter />");
  });
});
