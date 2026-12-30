// K-642: the U.S. Code's web said "Bills (51)" while 9,028 bills change it this session. The
// toggle counted the list the page sent (one page of 50 plus the look-ahead row), not the total.
// Every view of every code now shows the real total, and the web draws the newest bills on any page.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { StatuteBillTotal } from "@/components/LawViews";
import { WEB_BILL_CAP, statuteBillTotalText, webBillsLabel, webBillsNote } from "@/lib/statutes/views";

const read = (p: string) => readFileSync(join(__dirname, "..", p), "utf8");
const web = read("components/StatuteWeb.tsx");
const root = read("app/(public)/law/[state]/page.tsx");
// The reads behind both pages (K-1052).
const reads = read("lib/data/lawPages.ts");
const cite = read("app/(public)/law/[state]/[cite]/page.tsx");

describe("the web's Bills toggle", () => {
  it("counts every bill, not the list it was sent", () => {
    expect(webBillsLabel(9028)).toBe("Bills (9,028)");
    expect(webBillsLabel(0)).toBe("Bills");
    expect(web).toContain("{webBillsLabel(billTotal)}");
    expect(web).not.toMatch(/Bills\{bills\.length/);
  });

  it("says how many of the total it draws, and only when it draws fewer", () => {
    expect(webBillsNote(80, 9028)).toBe("The web draws 80 of the 9,028 bills: the newest that change a part shown.");
    expect(webBillsNote(12, 12)).toBeNull();
    expect(webBillsNote(0, 0)).toBeNull();
    expect(web).toContain("const BILL_CAP = WEB_BILL_CAP;");
  });
});

describe("the total above every view", () => {
  it("names the count, the scope, and the session, and links to the list", () => {
    expect(statuteBillTotalText(1, "this chapter", null)).toBe("1 bill changes this chapter this session.");
    expect(statuteBillTotalText(0, "the RCW", "2025-26")).toBe("No bill on file changes the RCW in 2025-26.");
    const html = renderToStaticMarkup(
      <StatuteBillTotal total={9028} scope="the United States Code" sessionName="119th Congress" />,
    );
    expect(html).toContain('<a href="#bills">9,028 bills</a> change the United States Code in 119th Congress.');
  });

  it("sits above the view on the code page and on every part page", () => {
    for (const src of [root, cite]) {
      const total = src.indexOf("<StatuteBillTotal");
      expect(total).toBeGreaterThan(-1);
      expect(total).toBeLessThan(src.indexOf("{shownViewBody}"));
    }
    expect(root).toContain("total={bills.total}");
    expect(cite).toContain("total={currentBills.total}");
  });
});

describe("the bills sent to the web and tree", () => {
  it("are the newest on any page of the list, with the real total", () => {
    expect(WEB_BILL_CAP).toBe(80);
    expect(reads).toMatch(/view === "web"\s+\? statuteBills\(client, code, null, WEB_BILL_CAP, sessionId\)/);
    expect(root).toContain("bills={(webBills ?? bills).rows.map(");
    expect(root).toContain("billTotal={bills.total}");
    expect(cite).toContain("billTotal={currentBills.total}");
  });
});
