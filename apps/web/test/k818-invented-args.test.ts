// K-818: the question set's first live run (K-817) failed 7 of 16 questions on optional arguments
// the on-device model made up. Those are dropped, looked up, or widened, and the result says so.
import { describe, expect, it } from "vitest";
import { coerceArgs, optionalIdKeys } from "@/lib/assistant/coerce";
import { resolveCommittee, resolveHandles, resolvePersonFilters } from "@/lib/assistant/resolve";
import { widenEmptySearch } from "@/lib/assistant/widen";
import { committeeInQuestion, fillCommitteeFromQuestion } from "@/lib/assistant/subjectArgs";

const ID = "01a2015f-b3b0-7028-9be9-aaa83e090010";
const ID2 = "01a20160-183c-7776-99e8-ac20ae240be8";
const votesSchema = {
  properties: {
    person_id: { type: "string", description: "A person_id from search_people." },
    session: { type: "string", description: "A session id from get_person_votes' sessions. Optional." },
    limit: { type: "integer" },
  },
  required: ["person_id"],
};

describe("an optional id the model made up is dropped (K-818)", () => {
  it("drops a session or version that is not an id, and keeps a real one", () => {
    expect(coerceArgs(votesSchema, { person_id: ID, session: "2024-2025", limit: 100 })).toEqual({
      args: { person_id: ID, limit: 100 }, ignored: ['session="2024-2025"'],
    });
    expect(coerceArgs(votesSchema, { person_id: ID, session: ID2 }).args).toEqual({ person_id: ID, session: ID2 });
    // A required id is left for the tool's own check.
    expect(coerceArgs(votesSchema, { person_id: "x" }).args).toEqual({ person_id: "x" });
  });

  it("never drops an argument that only mentions an id", () => {
    const schema = { properties: { subject: { type: "string", description: "bill_version:<version_id> for a bill version's saved answers." } } };
    expect(coerceArgs(schema, { subject: "bill_version:abc" }).args).toEqual({ subject: "bill_version:abc" });
    expect(optionalIdKeys(votesSchema, { person_id: ID, session: ID2 })).toEqual(["session"]);
  });
});

describe("a person's name in a person filter is looked up (K-818)", () => {
  const people = (rows: { person_id: string; name: string }[]) => async () => ({ people: rows });

  it("uses the one person a name finds, and drops a state or a name that finds nobody", async () => {
    expect(await resolvePersonFilters("find_bills", { sponsor: "Chris Corry" }, people([{ person_id: ID, name: "Chris Corry" }]))).toEqual({
      args: { sponsor: ID }, ignored: [],
    });
    expect(await resolvePersonFilters("count_bills", { sponsor: "New York", stage: "passed" }, people([]))).toEqual({
      args: { stage: "passed" }, ignored: ['sponsor="New York"'],
    });
    expect(await resolvePersonFilters("compare_votes", { person_id: ID, compare_with: "drew_stokesbary" }, people([{ person_id: ID2, name: "Drew Stokesbary" }]))).toEqual({
      args: { person_id: ID, compare_with: ID2 }, ignored: [],
    });
    expect(await resolvePersonFilters("find_bills", { sponsor: ID }, people([]))).toEqual({ args: { sponsor: ID }, ignored: [] });
  });

  it("resolves compare_votes' person written as a handle", async () => {
    const queries: unknown[] = [];
    const found = await resolveHandles("compare_votes", { person_id: "chris_corry" }, async (_n, a) => {
      queries.push(a.query);
      return { people: [{ person_id: ID, name: "Chris Corry" }] };
    });
    expect(found).toEqual({ kind: "ok", args: { person_id: ID } });
    expect(queries).toEqual(["chris corry"]);
  });
});

describe("a committee comes from the question, without its chamber (K-818)", () => {
  it("reads the committee a question names", () => {
    expect(committeeInQuestion("What has the Washington House Finance committee heard recently?")).toBe("Washington House Finance");
    expect(committeeInQuestion("When does the Committee on Appropriations meet?")).toBe("Appropriations");
    expect(committeeInQuestion("Who is Chris Corry?")).toBeNull();
  });

  it("fills a placeholder id, and keeps a real id or name", () => {
    const q = "What has the Washington House Finance committee heard recently?";
    expect(fillCommitteeFromQuestion("get_hearings", { committee_id: "0000000000", state: "Washington" }, q)).toEqual({ committee_id: "Washington House Finance", state: "Washington" });
    expect(fillCommitteeFromQuestion("get_hearings", { committee_id: ID }, q)).toEqual({ committee_id: ID });
    expect(fillCommitteeFromQuestion("get_hearings", { committee: "Finance" }, q)).toEqual({ committee: "Finance" });
    expect(fillCommitteeFromQuestion("get_bill", {}, q)).toEqual({});
  });

  it("treats a placeholder as no committee, and retries a name without its chamber", async () => {
    expect(await resolveCommittee("get_hearings", { committee_id: "0000000000", state: "wa" }, async () => ({ committees: [] }))).toEqual({ kind: "ok", args: { state: "wa" } });
    const queries: unknown[] = [];
    const found = await resolveCommittee("get_hearings", { committee_id: "Washington House Finance" }, async (_n, a) => {
      queries.push(a.query);
      return { committees: a.query === "Finance" ? [{ committee_id: ID, name: "Finance", chamber: "lower", state: "wa", active: true }] : [] };
    });
    expect(queries).toEqual(["House Finance", "Finance"]);
    expect(found).toEqual({ kind: "ok", args: { committee_id: ID } });
  });
});

describe("an empty read on one bill or committee is widened (K-818)", () => {
  it("drops a made-up lobbying client, and old hearing dates", async () => {
    const lobby = await widenEmptySearch("find_lobbying", { bill_id: ID, client: "Washington PDC" }, async (a) => ({ filings: a.client ? [] : [{ client: "Renewable Northwest" }] })) as Record<string, unknown>;
    expect(lobby.filings).toEqual([{ client: "Renewable Northwest" }]);
    expect(lobby.widened).toMatch(/client="Washington PDC"/);
    const hearings = await widenEmptySearch("get_hearings", { committee_id: ID, from: "2024-01-01", to: "2024-02-15" }, async (a) => ({ hearings: a.from ? [] : [{ date: "2026-12-01" }] })) as Record<string, unknown>;
    expect(hearings.hearings).toEqual([{ date: "2026-12-01" }]);
  });

  it("leaves a filing search with no bill alone", async () => {
    const empty = { filings: [] };
    expect(await widenEmptySearch("find_lobbying", { client: "Nobody" }, async () => empty)).toBe(empty);
  });
});

describe("a stage in words and a session the model named (K-819)", () => {
  const stageSchema = { properties: { stage: { type: "string", description: "introduced, in_committee, passed_committee, ... Optional." } } };

  it("maps a stage in plain words to its code, and drops one that is none", () => {
    expect(coerceArgs(stageSchema, { stage: "passed" }).args).toEqual({ stage: "passed_both" });
    expect(coerceArgs(stageSchema, { stage: "Signed into law" }).args).toEqual({ stage: "enacted" });
    expect(coerceArgs(stageSchema, { stage: "passed_origin" }).args).toEqual({ stage: "passed_origin" });
    expect(coerceArgs(stageSchema, { stage: "Sponsored" })).toEqual({ args: {}, ignored: ['stage="Sponsored"'] });
  });

  it("gives compare_votes the person's latest session in place of a word", async () => {
    const calls: string[] = [];
    const out = await resolvePersonFilters("compare_votes", { person_id: ID, compare_with: ID2, session: "current" }, async (name) => {
      calls.push(name);
      return { session: { id: ID2 }, sessions: [{ id: ID2 }] };
    });
    expect(calls).toEqual(["get_person_votes"]);
    expect(out).toEqual({ args: { person_id: ID, compare_with: ID2, session: ID2 }, ignored: ['session="current"'] });
    const kept = await resolvePersonFilters("compare_votes", { person_id: ID, session: ID }, async () => { throw new Error("no read"); });
    expect(kept.args.session).toBe(ID);
  });
});

describe("a state given as a lobbying client is dropped (K-819)", () => {
  it("drops a state name and keeps a real client", () => {
    const schema = { properties: { client: { type: "string", description: "Words in the client's published name, or an organization id. Optional." } } };
    expect(coerceArgs(schema, { client: "Washington" })).toEqual({ args: {}, ignored: ['client="Washington"'] });
    expect(coerceArgs(schema, { client: "Puget Sound Energy" }).args).toEqual({ client: "Puget Sound Energy" });
  });
});
