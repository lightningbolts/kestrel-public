// K-797: the page subject carries the entity's real UUID when the page rendered one on its main
// element, and falls back to the path id when it did not. Reading the attribute fetches nothing.
import { describe, expect, it } from "vitest";
import { pageSubject } from "@/lib/assistant/client/suggestion";

const BILL = "11111111-1111-4111-8111-111111111111";
const PERSON = "22222222-2222-4222-8222-222222222222";
const COMMITTEE = "33333333-3333-4333-8333-333333333333";
const VOTE = "44444444-4444-4444-8444-444444444444";
const LIST = "55555555-5555-4555-8555-555555555555";

type Shown = { heading?: string | null; billNumber?: string | null; subjectId?: string | null };

/** A Document that answers the page's heading, bill number, and one subject id. */
function page(shown: Shown): Document {
  return {
    querySelector: (selector: string) => {
      if (selector === "[data-subject-id]") {
        return shown.subjectId
          ? { getAttribute: (name: string) => (name === "data-subject-id" ? shown.subjectId : null) }
          : null;
      }
      const value = selector.includes("bill-no") ? shown.billNumber : shown.heading;
      return value === null || value === undefined ? null : { textContent: value };
    },
  } as unknown as Document;
}

describe("the page subject's real id", () => {
  it("reads a public bill's UUID from the page it loaded", () => {
    expect(
      pageSubject(page({ heading: "A long official title", billNumber: "HB 1960", subjectId: BILL }), "/bills/wa/2025-26/HB-1960"),
    ).toEqual({ type: "bill", id: BILL, title: "HB 1960" });
  });

  it("reads a workspace bill's UUID", () => {
    expect(
      pageSubject(page({ heading: "A long official title", billNumber: "HB 1960", subjectId: BILL }), `/w/firm/bills/${BILL}`),
    ).toEqual({ type: "bill", id: BILL, title: "HB 1960" });
  });

  it("reads a person, a committee, a vote, and a list UUID", () => {
    expect(pageSubject(page({ heading: "Rep. Ann Example", subjectId: PERSON }), "/people/rep-ann")).toEqual({
      type: "person",
      id: PERSON,
      title: "Rep. Ann Example",
    });
    expect(pageSubject(page({ heading: "House Ways and Means", subjectId: COMMITTEE }), "/committees/hwam")).toEqual({
      type: "committee",
      id: COMMITTEE,
      title: "House Ways and Means",
    });
    expect(pageSubject(page({ heading: "Final passage", subjectId: VOTE }), "/votes/final-passage")).toEqual({
      type: "vote",
      id: VOTE,
      title: "Final passage",
    });
    expect(pageSubject(page({ heading: "Tenants bills", subjectId: LIST }), "/w/firm/lists/list-1")).toEqual({
      type: "list",
      id: LIST,
      title: "Tenants bills",
    });
  });

  it("falls back to the path id when the page rendered no real id", () => {
    expect(pageSubject(page({ heading: "Rep. Ann Example" }), "/people/rep-ann")).toEqual({
      type: "person",
      id: "rep-ann",
      title: "Rep. Ann Example",
    });
    expect(pageSubject(page({ heading: "Not a UUID", subjectId: "not-a-uuid" }), "/committees/hwam")).toEqual({
      type: "committee",
      id: "hwam",
      title: "Not a UUID",
    });
  });
});
