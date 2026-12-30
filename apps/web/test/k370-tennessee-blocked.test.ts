// K-370 (decision 0440): Tennessee's text hosts disallow every crawler in robots.txt (decisions
// 0420 and 0429), so the page marks the site blocked at once and queues nothing.
import { describe, expect, it } from "vitest";
import { BLOCKED_TEXT_HOSTS, blockedTextUrl } from "@/lib/blockedSites";

describe("Tennessee bill text", () => {
  it("is on a blocked site, on every capitol.tn.gov host", () => {
    for (const host of ["capitol.tn.gov", "www.capitol.tn.gov", "wapp.capitol.tn.gov"]) {
      expect(BLOCKED_TEXT_HOSTS).toContain(host);
      expect(blockedTextUrl(`https://${host}/Bills/114/Bill/HB0001.pdf`)).toBe(true);
    }
    expect(blockedTextUrl("https://WWW.CAPITOL.TN.GOV/Bills/114/Bill/HB0001.pdf")).toBe(true);
    expect(blockedTextUrl("https://www.tn.gov/x.pdf")).toBe(false);
  });

  it("leaves Indiana's text fetchable", () => {
    expect(
      blockedTextUrl("https://iga.in.gov/pdf-documents/125/2027/house/bills/HB1001/HB1001.01.INTR.pdf"),
    ).toBe(false);
  });
});
