// K-1098: the same helper for the names in an alert: a stored line about a filing, and an event's
// organizations. What is stored is not touched, and a name in mixed case reads as filed.
import { describe, expect, it } from "vitest";
import { casedAlert, casedFiling, casedOrgs } from "../lib/nameCase";

describe("names in alerts", () => {
  it("reads a stored lobbying alert in the helper's form", () => {
    const stored = { path: "/lobbying/orgs/1", title: "APPLE INC.", detail: "New lobbying filing by SUMMIT HEALTH PARTNERS, INC. for APPLE INC., period starting January 1, 2026" };
    expect(casedAlert(stored)).toEqual({
      path: "/lobbying/orgs/1",
      title: "Apple Inc.",
      detail: "New lobbying filing by Summit Health Partners, Inc. for Apple Inc., period starting January 1, 2026",
    });
    expect(stored.title).toBe("APPLE INC.");
    // One alert for both kinds: the bill's sentence follows the filings'.
    expect(casedFiling("2 new lobbying filings for APPLE INC. Newly named bill: SB 123")).toBe("2 new lobbying filings for Apple Inc. Newly named bill: SB 123");
    expect(casedAlert({ path: "/lobbying/orgs/1", title: "McKinsey & Company eHealth", detail: "2 new lobbying filings for McKinsey & Company eHealth" }).detail).toBe(
      "2 new lobbying filings for McKinsey & Company eHealth",
    );
  });

  it("leaves a rule's alert as stored", () => {
    const rule = { path: "/rules/filings/1", title: "WSR 26-01-001: APPLE INC.", detail: "Comments close" };
    expect(casedAlert(rule)).toBe(rule);
  });

  it("reads an event's organizations in the helper's form", () => {
    const payload = { orgs: [{ orgId: "1", name: "APPLE INC." }, { orgId: "2", name: "eHealth Alliance" }], kinds: ["report"] };
    expect(casedOrgs(payload)).toEqual({ ...payload, orgs: [{ orgId: "1", name: "Apple Inc." }, { orgId: "2", name: "eHealth Alliance" }] });
    expect(casedOrgs({ counts: {} })).toEqual({ counts: {} });
  });
});
