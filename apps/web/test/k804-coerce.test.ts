import { describe, expect, it } from "vitest";
import { coerceArgs } from "@/lib/assistant/coerce";

const PEOPLE = {
  properties: {
    query: { type: "string" }, state: { type: "string" }, chamber: { type: "string", enum: ["lower", "upper"] },
    limit: { type: "integer" },
  },
  required: ["query"],
};

describe("tool arguments as people say them (K-804)", () => {
  it("reads a chamber, a state name and a number in words a model uses", () => {
    expect(coerceArgs(PEOPLE, { query: "Chris Corry", chamber: "House", state: "Washington", limit: "5" })).toEqual({
      args: { query: "Chris Corry", chamber: "lower", state: "wa", limit: 5 }, ignored: [],
    });
    expect(coerceArgs(PEOPLE, { query: "x", chamber: "Senate", state: "WA" }).args).toEqual({ query: "x", chamber: "upper", state: "wa" });
    expect(coerceArgs(PEOPLE, { query: "x", state: "Congress" }).args.state).toBe("us");
  });

  it("drops an optional filter it cannot read and names it, instead of failing the call", () => {
    expect(coerceArgs(PEOPLE, { query: "Chris Corry", chamber: "both", state: "Atlantis" })).toEqual({
      args: { query: "Chris Corry" }, ignored: ['chamber="both"', 'state="Atlantis"'],
    });
  });

  it("drops empty optional filters and keeps a required value for the tool's own check", () => {
    expect(coerceArgs(PEOPLE, { query: "", chamber: "", state: null })).toEqual({ args: { query: "" }, ignored: [] });
  });

  it("matches other enums without regard to case, spaces or dashes", () => {
    const schema = { properties: { side: { type: "string", enum: ["all", "support", "oppose"] }, group_by: { type: "string", enum: ["bill_type", "stage"] } } };
    expect(coerceArgs(schema, { side: "Support", group_by: "bill type" }).args).toEqual({ side: "support", group_by: "bill_type" });
  });

  it("leaves unknown names for the tool to report", () => {
    expect(coerceArgs(PEOPLE, { query: "x", party: "D" }).args).toEqual({ query: "x", party: "D" });
  });
});

import { renameArgs } from "@/lib/assistant/coerce";

describe("argument names a model gets nearly right (K-807)", () => {
  const COUNT = { properties: { states: { type: "array" }, stage: { type: "string" } } };
  it("turns state into a states list where the tool takes states", () => {
    expect(renameArgs(COUNT, { state: "NY", stage: "enacted" })).toEqual({ states: ["ny"], stage: "enacted" });
    expect(renameArgs(COUNT, { states: "Washington and Oregon" })).toEqual({ states: ["wa", "or"] });
    expect(renameArgs(COUNT, { states: ["NY"] })).toEqual({ states: ["ny"] });
  });
  it("leaves a tool that takes state alone", () => {
    const PEOPLE = { properties: { state: { type: "string" } } };
    expect(renameArgs(PEOPLE, { state: "NY" })).toEqual({ state: "NY" });
  });
});
