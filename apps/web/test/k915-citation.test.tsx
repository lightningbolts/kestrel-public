// K-915: the versioned citation formatter, clipboard writer, and quiet CopyCitationButton.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { CopyCitationButton, copyCitation, formatCitation, type Citation } from "@/components/CopyCitationButton";

const BILL: Citation = {
  jurisdiction: "Washington",
  session: "2025-26 Regular Session",
  label: "HB 1427",
  title: "Concerning affordable housing",
  versionLabel: "Engrossed Substitute House Bill",
  status: "In committee",
  source: "https://app.leg.wa.gov/billsummary?BillNumber=1427",
  url: "https://kestrel.example/bills/wa/2025-2026/hb-1427",
};

describe("formatCitation", () => {
  it("builds a lobbyist- and lawyer-ready plain-text citation with place, session, version, status, source, and canonical URL", () => {
    const { text } = formatCitation(BILL);
    expect(text).toContain("Washington, 2025-26 Regular Session: HB 1427, Concerning affordable housing (Engrossed Substitute House Bill).");
    expect(text).toContain("In committee.");
    expect(text).toContain("Official source: https://app.leg.wa.gov/billsummary?BillNumber=1427.");
    expect(text).toContain("Canonical: https://kestrel.example/bills/wa/2025-2026/hb-1427");
  });

  it("omits the version label when none is present, as on a vote citation", () => {
    const { text } = formatCitation({
      jurisdiction: "Washington",
      session: "136th General Assembly",
      label: "HB 1",
      status: "Passed, 3 to 2",
      url: "https://kestrel.example/votes/v1",
    });
    expect(text).not.toContain("(");
    expect(text).toContain("Washington, 136th General Assembly: HB 1.");
    expect(text).toContain("Passed, 3 to 2.");
    expect(text).toContain("Canonical: https://kestrel.example/votes/v1");
  });

  it("escapes HTML and links the source and canonical URL", () => {
    const { html } = formatCitation({
      ...BILL,
      title: "Housing <script>alert(1)</script> & \"rent\"",
      source: "https://example.test/a?x=1&y=2",
      url: "https://kestrel.example/bills/wa/2025-2026/hb-1427",
    });
    expect(html).not.toContain("<script>");
    expect(html).toContain("&lt;script&gt;");
    expect(html).toContain("&amp;");
    expect(html).toContain('<a href="https://kestrel.example/bills/wa/2025-2026/hb-1427">');
    expect(html).toContain("Engrossed Substitute House Bill");
    expect(html).toContain("In committee.");
  });
});

describe("copyCitation", () => {
  class FakeClipboardItem {
    items: Record<string, unknown>;
    constructor(items: Record<string, unknown>) {
      this.items = items;
    }
  }

  it("writes both text/plain and text/html through ClipboardItem when supported", async () => {
    const written: unknown[][] = [];
    const clip = {
      write: async (items: unknown[]) => {
        written.push(items);
      },
    };
    const copied = await copyCitation(BILL, clip, FakeClipboardItem as never);
    expect(copied).toBe(true);
    expect(written).toHaveLength(1);
    const item = written[0]![0] as FakeClipboardItem;
    expect(Object.keys(item.items).sort()).toEqual(["text/html", "text/plain"]);
    const plain = item.items["text/plain"] as Blob;
    const html = item.items["text/html"] as Blob;
    expect(plain.type).toBe("text/plain");
    expect(html.type).toBe("text/html");
    expect(await plain.text()).toBe(formatCitation(BILL).text);
    expect(await html.text()).toContain("<strong>HB 1427");
  });

  it("falls back to writeText when rich clipboard writing is refused or unavailable", async () => {
    const texts: string[] = [];
    const fallback = {
      write: async () => {
        throw new Error("not allowed");
      },
      writeText: async (text: string) => {
        texts.push(text);
      },
    };
    expect(await copyCitation(BILL, fallback, FakeClipboardItem as never)).toBe(true);
    expect(texts).toEqual([formatCitation(BILL).text]);
    expect(await copyCitation(BILL, { writeText: async (text: string) => void texts.push(text) }, undefined)).toBe(true);
    expect(texts).toHaveLength(2);
  });

  it("reports no copy when there is no clipboard", async () => {
    expect(await copyCitation(BILL, null, undefined)).toBe(false);
  });
});

describe("CopyCitationButton", () => {
  it("renders a quiet .btn button at the shared control height with no icon, sparkle, or gradient, and calls showToast", () => {
    const html = renderToStaticMarkup(<CopyCitationButton citation={BILL} />);
    expect(html).toContain('<button type="button" class="btn js-only">Copy citation</button>');
    const src = readFileSync(join(__dirname, "..", "components", "CopyCitationButton.tsx"), "utf8");
    expect(src).toContain('showToast("Citation copied")');
    expect(src).not.toContain("<svg");
    expect(src).not.toContain("gradient");
    expect(src).not.toContain("sparkle");
  });

  it("renders a server-side details fallback carrying the formatted citation for no-JS readers", () => {
    const html = renderToStaticMarkup(<CopyCitationButton citation={BILL} />);
    expect(html).toContain('<details class="citation-fallback">');
    expect(html).toContain("<summary>Citation</summary>");
    expect(html).toContain(formatCitation(BILL).text);
    expect(html.indexOf("<details")).toBeGreaterThan(html.indexOf("Copy citation"));
  });
});
