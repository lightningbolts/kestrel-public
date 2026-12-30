// K-946: a bill title is never cut off, and the saved bill shows one "Saved (N)" control.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import type { SavedBill } from "@/lib/localShortlist";

const held = vi.hoisted(() => ({ bills: [] as SavedBill[] }));
vi.mock("@/lib/localShortlist", async (orig) => ({ ...(await orig<object>()), serverShortlist: () => held.bills }));
const { LocalShortlist } = await import("@/components/LocalShortlist");

const read = (p: string) => readFileSync(join(__dirname, "..", p), "utf8");
const bill: SavedBill = {
  billId: "00000000-0000-4000-8000-000000000001",
  identifier: "HB 1001",
  title: "Concerning housing",
  href: "/bills/wa/2027-2028/hb-1001",
};

describe("the bill title", () => {
  it("never clamps a normal title with an ellipsis", () => {
    const css = read("app/styles/bill-page.css");
    const rule = css.match(/\.bill-title-clamp\s*\{[^}]*\}/)?.[0] ?? "";
    expect(rule).not.toMatch(/-webkit-line-clamp|line-clamp|overflow:\s*hidden/);
    expect(rule).toContain("line-height: 1.16");
  });

  it("puts the header buttons under the title when there is not enough room", () => {
    const css = read("app/styles/bills.css");
    expect(css).toMatch(/@media \(max-width: 1024px\) \{\s*main:has\(\.bill-page, \.text-page\) \.head \{ grid-template-columns: minmax\(0, 1fr\); \}/);
    // The K-953 title-first grid and citation rules stay.
    expect(css).toMatch(/main:has\(\.bill-page, \.text-page\) \.head \{ margin-top: 36px; display: grid; grid-template-columns: minmax\(0, 1fr\) fit-content\(60%\);/);
  });
});

describe("the saved pair", () => {
  it("shows only the one Saved (1) control for a bill saved in this browser", () => {
    held.bills = [bill];
    const html = renderToStaticMarkup(<LocalShortlist signedIn={false} bill={bill} />);
    expect(html).toContain("Saved (1)");
    expect(html).not.toContain("aria-pressed");
    expect(html.match(/>Saved</g)).toBeNull();
    expect(html).not.toContain(">Save<");
  });

  it("still offers Save before this bill is saved", () => {
    held.bills = [];
    const html = renderToStaticMarkup(<LocalShortlist signedIn={false} bill={bill} />);
    expect(html).toContain('aria-pressed="false"');
    expect(html).toContain("Save");
  });
});
