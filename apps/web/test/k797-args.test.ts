// K-797: the first read is seeded with the page subject's real UUID when the model named the page
// instead. Another record's number is left alone so the tool's refusal sends the model to search.
import { describe, expect, it } from "vitest";
import type { AssistantSubject } from "@/lib/assistant/rules";
import { repairToolArgs } from "@/lib/assistant/subjectArgs";

const UUID = "11111111-1111-4111-8111-111111111111";
const OTHER = "99999999-9999-4999-8999-999999999999";

const bill: AssistantSubject = { type: "bill", id: UUID, title: "HB 1960" };

describe("repairing the first tool call", () => {
  it("replaces the page's title, path id, or an empty value with its UUID", () => {
    for (const given of ["HB 1960", "hb-1960", "wa/2025-26/HB-1960", "", "   ", undefined]) {
      expect(repairToolArgs("get_bill", { bill_id: given }, bill), String(given)).toEqual({ bill_id: UUID });
    }
    expect(repairToolArgs("get_bill", {}, bill)).toEqual({ bill_id: UUID });
    expect(
      repairToolArgs("get_bill", { bill_id: "us/2025-2026/HR1520" }, { type: "bill", id: UUID, title: "H.R. 1520" }),
    ).toEqual({ bill_id: UUID });
  });

  it("leaves a real UUID and another bill's number alone", () => {
    expect(repairToolArgs("get_bill", { bill_id: OTHER }, bill)).toEqual({ bill_id: OTHER });
    expect(repairToolArgs("get_bill", { bill_id: "HB 9999" }, bill)).toEqual({ bill_id: "HB 9999" });
  });

  it("maps each subject kind to its own argument", () => {
    expect(repairToolArgs("get_person", { person_id: "Rep. Ann Example" }, { type: "person", id: UUID, title: "Rep. Ann Example" })).toEqual({
      person_id: UUID,
    });
    expect(repairToolArgs("get_committee", { committee_id: "" }, { type: "committee", id: UUID, title: "Ways and Means" })).toEqual({
      committee_id: UUID,
    });
    expect(repairToolArgs("get_vote", { vote_id: "" }, { type: "vote", id: UUID, title: "Final passage" })).toEqual({ vote_id: UUID });
    expect(repairToolArgs("get_list", { list_id: "" }, { type: "list", id: UUID, title: "Tenants bills" })).toEqual({ list_id: UUID });
  });

  it("changes nothing for a path-id subject, a missing subject, or a tool that takes no such id", () => {
    expect(repairToolArgs("get_bill", { bill_id: "HB 1960" }, { type: "bill", id: "wa/2025-26/HB-1960", title: "HB 1960" })).toEqual({
      bill_id: "HB 1960",
    });
    expect(repairToolArgs("get_bill", { bill_id: "HB 1960" }, null)).toEqual({ bill_id: "HB 1960" });
    expect(repairToolArgs("get_bill", { bill_id: "HB 1960" }, { type: "dashboard", id: UUID, title: "Washington" })).toEqual({
      bill_id: "HB 1960",
    });
    expect(repairToolArgs("search_bills", { query: "HB 1960" }, bill)).toEqual({ query: "HB 1960" });
  });
});

it("repairs a bill title for get_vote while leaving a single vote lookup alone", () => {
  const subject = { type: "bill", id: UUID, title: "HB 1960" };
  expect(repairToolArgs("get_vote", { bill_id: "HB 1960" }, subject)).toEqual({ bill_id: UUID });
  expect(repairToolArgs("get_vote", { vote_id: UUID }, subject)).toEqual({ vote_id: UUID });
});
