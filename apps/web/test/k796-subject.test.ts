// K-796: the page subject the dialog sends with a turn. It comes only from what the page already
// shows (the heading and, for a bill, the bill number), so opening the dialog reads nothing new on
// the server (rule 25). The existing suggestion keeps its exact output.
import { describe, expect, it } from "vitest";
import { pageSubject, suggestionFromDocument } from "@/lib/assistant/client/suggestion";

type Shown = { heading?: string | null; billNumber?: string | null };

/** A Document that answers only the two selectors the page already draws. */
function page(shown: Shown): Document {
  return {
    querySelector: (selector: string) => {
      const value = selector.includes("bill-no") ? shown.billNumber : shown.heading;
      return value === null || value === undefined ? null : { textContent: value };
    },
  } as unknown as Document;
}

describe("the page subject", () => {
  it("reads a public bill's number and its three path segments", () => {
    expect(pageSubject(page({ heading: "A long official title", billNumber: "H.R. 1520" }), "/bills/us/2025-2026/HR1520")).toEqual({
      type: "bill",
      id: "us/2025-2026/HR1520",
      title: "H.R. 1520",
    });
  });

  it("reads a workspace bill by its own id and number", () => {
    expect(
      pageSubject(page({ heading: "A long official title", billNumber: "HB 1000" }), "/w/firm/bills/11111111-1111-4111-8111-111111111111"),
    ).toEqual({ type: "bill", id: "11111111-1111-4111-8111-111111111111", title: "HB 1000" });
  });

  it("reads a person, a committee, and a vote from the heading", () => {
    expect(pageSubject(page({ heading: "Rep. Ann Example" }), "/people/abc")).toEqual({
      type: "person",
      id: "abc",
      title: "Rep. Ann Example",
    });
    expect(pageSubject(page({ heading: "House Ways and Means" }), "/committees/abc")).toEqual({
      type: "committee",
      id: "abc",
      title: "House Ways and Means",
    });
    expect(pageSubject(page({ heading: "Final passage" }), "/votes/abc")).toEqual({
      type: "vote",
      id: "abc",
      title: "Final passage",
    });
  });

  it("reads a dashboard's path after /dashboards", () => {
    expect(pageSubject(page({ heading: "Washington" }), "/dashboards/wa")).toEqual({
      type: "dashboard",
      id: "wa",
      title: "Washington",
    });
    expect(pageSubject(page({ heading: "District map" }), "/dashboards/districts/wa")).toEqual({
      type: "dashboard",
      id: "districts/wa",
      title: "District map",
    });
  });

  it("reads a workspace list and a law cite", () => {
    expect(pageSubject(page({ heading: "Tenants bills" }), "/w/firm/lists/list-1")).toEqual({
      type: "list",
      id: "list-1",
      title: "Tenants bills",
    });
    expect(pageSubject(page({ heading: "Public records" }), "/law/wa/rcw-42.56.070")).toEqual({
      type: "law",
      id: "wa/rcw-42.56.070",
      title: "Public records",
    });
  });

  it("is null on a page with no subject", () => {
    expect(pageSubject(page({ heading: "Bills" }), "/bills")).toBeNull();
    expect(pageSubject(page({ heading: "Kestrel" }), "/")).toBeNull();
    expect(pageSubject(page({ heading: "Legislator not found" }), "/people/abc")).toBeNull();
    expect(pageSubject(page({ heading: null }), "/people/abc")).toBeNull();
  });

  it("shortens a long title exactly as the suggestion does", () => {
    const heading = "A".repeat(100);
    const subject = pageSubject(page({ heading }), "/people/abc");
    expect(subject?.title).toBe(`${"A".repeat(71)}...`);
    expect(subject?.title).toHaveLength(74);
  });

  it("keeps the K-737 suggestion byte-identical", () => {
    expect(suggestionFromDocument(page({ heading: "A long official title", billNumber: "HB 1000" }), "/bills/wa/2025-2026/hb-1000")).toBe(
      "Ask about HB 1000",
    );
    expect(suggestionFromDocument(page({ heading: "Rep. Ann Example" }), "/people/abc")).toBe("Ask about Rep. Ann Example");
    expect(suggestionFromDocument(page({ heading: "House Ways and Means" }), "/committees/abc")).toBe("Ask about House Ways and Means");
    expect(suggestionFromDocument(page({ heading: "Final passage" }), "/votes/abc")).toBe("Ask about Final passage");
    expect(suggestionFromDocument(page({ heading: "Washington" }), "/dashboards/wa")).toBe("Ask about Washington");
    expect(suggestionFromDocument(page({ heading: "Bills" }), "/bills")).toBeNull();
  });
});
