// K-814: "Who sponsored Washington HB 1960?" reached get_bill as { bill_id: "HB 1960" } with no
// state, and the server read Hawaii's HB 1960. The question's state joins a bill the model named
// when that bill is the question's bill.
import { describe, expect, it } from "vitest";
import { fillBillFromQuestion } from "@/lib/assistant/subjectArgs";

describe("the question's state on a bill the model named (K-814)", () => {
  const q = "Who sponsored Washington HB 1960, and how did the House vote on it?";

  it("adds the state when the model's bill is the question's bill", () => {
    expect(fillBillFromQuestion("get_bill", { bill_id: "HB 1960" }, q)).toEqual({ bill_id: "HB 1960", state: "wa" });
    expect(fillBillFromQuestion("get_bill", { bill_id: "hb1960" }, q)).toEqual({ bill_id: "hb1960", state: "wa" });
    expect(fillBillFromQuestion("get_vote", { bill_id: "HB 1960" }, q)).toEqual({ bill_id: "HB 1960", state: "wa" });
  });

  it("leaves a state the model gave, an id, another bill, and a question with no state", () => {
    expect(fillBillFromQuestion("get_bill", { bill_id: "HB 1960", state: "hi" }, q)).toEqual({ bill_id: "HB 1960", state: "hi" });
    const id = "01a2008d-b4f2-7431-aba9-97324594eec6";
    expect(fillBillFromQuestion("get_bill", { bill_id: id }, q)).toEqual({ bill_id: id });
    expect(fillBillFromQuestion("get_bill", { bill_id: "SB 5001" }, q)).toEqual({ bill_id: "SB 5001" });
    expect(fillBillFromQuestion("get_bill", { bill_id: "HB 1960" }, "Who sponsored HB 1960?")).toEqual({ bill_id: "HB 1960" });
  });
});

import { resolveHandles } from "@/lib/assistant/resolve";

describe("lobbying filings take a bill number like the bill tools (K-814)", () => {
  const BILL = "01a2008d-b4f2-7431-aba9-97324594eec6";
  const search = async (name: string, args: Record<string, unknown>) =>
    name === "search_bills" && args.state === "wa"
      ? { bills: [{ bill_id: BILL, identifier: "HB 1960", state: "wa", session: "2025-2026", title: "Renewable energy" }] }
      : { bills: [] };

  it("resolves a bill number and state to the bill's id", async () => {
    expect(await resolveHandles("find_lobbying", { bill_id: "HB 1960", state: "wa" }, search)).toEqual({ kind: "ok", args: { bill_id: BILL } });
  });

  it("leaves a filing search with no bill alone", async () => {
    expect(await resolveHandles("find_lobbying", { client: "Puget Sound Energy" }, search)).toEqual({ kind: "ok", args: { client: "Puget Sound Energy" } });
  });
});
