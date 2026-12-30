import { describe, expect, it } from "vitest";
import { firstRead, followup, listProposal } from "@/lib/assistant/onDevice/followup";
import { runOnDeviceTurn, type OnDeviceEvent } from "@/lib/assistant/onDevice";
import { plainAnswer } from "@/lib/assistant/onDevice/plain";
import { summarize } from "@/lib/assistant/onDevice/digest";
import { onDeviceSources } from "@/lib/assistant/client/onDeviceView";
import { sourceLabel } from "@/lib/assistant/client/view";
import { toolDefsFor } from "@/lib/assistant/tools";
import { ChatWriter, loadThreadMessages } from "@/lib/assistant/client/history";
import type { ChatSubject } from "@/lib/assistant/onDevice/followup";

const origin = "https://kestrel.test";
const id = "01a20161-837a-7b61-85d8-cd3ba7b8043c";
const name = "Sharon Tomiko Santos";
const person = { name, person_id: id, state: "WA", url: origin + "/people/" + id,
  committees: [{ name: "Education", url: origin + "/committees/" + id }],
  bills_total: 110, bills: Array.from({ length: 110 }, (_, i) => ({
    identifier: "HB " + (1000 + i), title: "Schools", url: origin + "/bills/wa/2025/hb-" + (1000 + i),
  })),
  votes: [{ identifier: "HB 1001", position: "Nay", motion: "Final passage", url: origin + "/votes/" + id }],
};

async function ask(question: string, results: Record<string, unknown>, previous?: ChatSubject, answer = "Education and HB 1001.") {
  const calls: { name: string; args: Record<string, unknown> }[] = [];
  const events: OnDeviceEvent[] = [];
  const tools = Object.keys(results).map(name => ({ name, description: "Read.", inputSchema: {
    type: "object", properties: { person_id: {}, bill_id: {}, committee_id: {}, state: {}, list_id: {}, workspace: {}, bill_ids: {}, sponsor: {}, states: {} },
  } }));
  const result = await runOnDeviceTurn({ question, previous }, {
    origin, onEvent: e => events.push(e),
    languageModel: { availability: async () => "available", create: async () => ({
      prompt: async () => JSON.stringify(calls.length ? { answer } : { tool: tools[0]!.name, args: {} }), destroy() {},
    }) },
    fetch: async (_, init) => {
      const body = JSON.parse(String(init?.body));
      if (body.start) return Response.json({ tools, turn: "t" });
      calls.push(body);
      return Response.json({ result: results[body.name] });
    },
  });
  return { result, calls, events };
}

it("removes id clauses, including parenthetical and inline ids", () => {
  expect(plainAnswer("Santos represents district 37. Her person ID is " + id + ".")).toBe("Santos represents district 37.");
  expect(plainAnswer("Santos (person_id: " + id + ") serves.")).toBe("Santos serves.");
  expect(plainAnswer("Santos, whose person ID is " + id + ", serves.")).toBe("Santos serves.");
});

it("summarizes a profile before the raw record", () => {
  const text = summarize("get_person", person)!;
  for (const part of [name, "Education", "110", "HB 1000", "HB 1002", "Nay"]) expect(text).toContain(part);
  expect(text).not.toContain("HB 1003");
});

it("keeps only named sources and the primary profile, without a display limit", async () => {
  const { result } = await ask("Ask about " + name, { get_person: person });
  const sources = onDeviceSources(result.answer!, result.checks, result.sources, origin);
  expect(sources.map(s => s.label)).toEqual([name, "Education", "HB 1001 — Schools"]);
  expect(sourceLabel(person.committees[0]!.url)).toBe("Committee");
  expect(onDeviceSources("See " + person.bills.map(b => b.url).join(" "), result.checks, [], origin)).toHaveLength(person.bills.length);
  let bodies: { sources: unknown[] }[] = [];
  const saved = await new ChatWriter(id).save(async (_, init) => {
    bodies = JSON.parse(String(init?.body)).messages;
    return new Response(null, { status: 200 });
  }, { question: name, answer: result.answer!, checks: result.checks!, sources, steps: result.steps,
    mode: "on_device", model: result.model, provider: "on_device" }, { workspaceId: null, clientId: null });
  expect(saved).toBe(true);
  expect(bodies[1]?.sources).toEqual(sources);
});

it("scopes the policy follow-up even when Nano asks for arbitrary bills", async () => {
  const first = await ask("Ask about " + name, { get_person: person });
  const previous = first.result.checks?.subject;
  expect(previous).toMatchObject({ type: "person", id, title: name, state: "wa" });
  const next = await ask("No way, what types of policies has she supported or opposed", { find_bills: {}, get_person_votes: { votes: [] } }, previous);
  expect(next.calls[0]).toMatchObject({ name: "get_person_votes", args: { person_id: id } });
  const other = await ask("How did Chris Corry vote on it?", { get_person_votes: {} }, previous);
  expect(other.calls[0]?.args.person_id).toBe("Chris Corry");
});

it("keeps a bill across two follow-ups and a committee for its agenda", async () => {
  const bill = { bill_id: id, identifier: "HB 1960", state: "WA" };
  let previous = (await ask("Washington HB 1960", { get_bill: bill })).result.checks?.subject;
  for (const q of ["Who sponsored it?", "How did the House vote on it?"]) {
    const turn = await ask(q, { get_bill: bill }, previous);
    expect(turn.calls[0]?.args.bill_id).toBe(id);
    previous = turn.result.checks?.subject;
  }
  const first = await ask("Washington House Finance committee", { get_committee: { committee: { committee_id: id, name: "Finance", state: "WA" } } });
  const next = await ask("What's on its next agenda?", { get_hearings: {} }, first.result.checks?.subject);
  expect(next.calls[0]?.args.committee_id).toBe(id);
});

it("proposes only the resolved bill and first list", async () => {
  const list = { workspace: "demo", name: "Ask harness", list_id: crypto.randomUUID() };
  const first = await ask("What's on my lists?", { get_list: { candidates: [list, { ...list, list_id: id }] } });
  const card = { ok: true, id, workspace: { id, name: "Demo" }, items: [{ kind: "add_to_list", label: "Add HB 1960 to Ask harness", args: {} }] };
  const next = await ask("add Washington HB 1960 to the first one", {
    get_bill: { bill_id: id, identifier: "HB 1960", state: "WA" }, propose_add_to_list: card,
  }, first.result.checks?.subject);
  expect(next.calls[1]).toMatchObject({ name: "propose_add_to_list", args: { workspace: "demo", list_id: list.list_id, bill_ids: [id] } });
  expect(next.events).toContainEqual(expect.objectContaining({ type: "proposal", items: card.items }));
});

it("keeps readable links, including votes, when ids occur in destinations or labels", async () => {
  expect(plainAnswer("See [Santos](/people/" + id + ").")).toBe("See [Santos](/people/" + id + ").");
  expect(plainAnswer("See [" + id + "](/people/" + id + ").")).toBe("See [Legislator profile](/people/" + id + ").");
  expect(plainAnswer("Santos (" + id + ") serves.")).toBe("Santos serves.");
  expect(plainAnswer("Santos serves, and her person ID is " + id + ".")).toBe("Santos serves.");
  const { result } = await ask("Ask about " + name, { get_person: person }, undefined, "See [vote](/votes/" + id + ").");
  expect(result.checks?.links.labels?.[origin + "/votes/" + id]).toMatch(/final passage/i);
});

it("keeps the subject when a chat reopens and scopes a sponsored bill search", async () => {
  const first = await ask("Ask about " + name, { get_person: person });
  const saved = { id, role: "assistant", body: first.result.answer, checks: first.result.checks };
  const messages = await loadThreadMessages(async () => Response.json({ messages: [saved] }), id);
  const next = await ask("Which bills did she sponsor?", { find_bills: {} }, messages[0]?.checks?.subject);
  expect(next.calls[0]?.args).toMatchObject({ sponsor: id, states: ["wa"] });
});

it("keeps the committee from a hearings lookup", async () => {
  const first = await ask("What did Washington House Finance committee hear?", {
    get_hearings: { hearings: [{ committee_id: id, committee: "Finance", state: "WA" }] },
  });
  expect(first.result.checks?.subject).toMatchObject({ id, title: "Finance", type: "committee" });
});

it("offers only the list proposal to eligible on-device accounts", () => {
  const offered = (tier: "public" | "team", guest: boolean) => toolDefsFor(tier, true, guest, true)
    .map(t => t.name).filter(n => n.startsWith("propose_"));
  expect(offered("team", false)).toEqual(["propose_add_to_list"]);
  expect(offered("team", true)).toEqual([]);
  expect(offered("public", false)).toEqual([]);
});

it("saves all 130 links on a legacy turn", async () => {
  const sources = Array.from({ length: 130 }, (_, n) => ({ label: "HB " + n, href: "/bills/wa/2026/hb-" + n }));
  const { result } = await ask("Ask about " + name, { get_person: person });
  const saved = await new ChatWriter(id).save(async (_, init) => {
    const [, answer] = JSON.parse(String(init?.body)).messages;
    expect(answer).toMatchObject({ role: "assistant", sources });
    return new Response(null, { status: 200 });
  }, { question: name, answer: result.answer!, checks: result.checks!, sources, steps: [],
    mode: "on_device", model: result.model, provider: "on_device" }, { workspaceId: null, clientId: null });
  expect(saved).toBe(true);
});

describe("list follow-up phrasing (review of K-837)", () => {
  const list = { type: "list", id: "l1", title: "Energy", workspace: "acme" } as const;
  const bill = { type: "bill", id: "b1", title: "HB 1960", state: "wa" } as const;

  it("reads the lists for other ways of asking", () => {
    for (const q of ["What's on my lists?", "Show my lists", "Which bills are on my list?"]) {
      expect(firstRead(q, undefined, ["get_list"])).toEqual({ name: "get_list", args: {} });
    }
    expect(firstRead("Add WA HB 1960 to my list", undefined, ["get_list"])).toBeUndefined();
  });

  it("proposes the add for other ways of naming the list just read", () => {
    for (const q of ["add Washington HB 1960 to the first one", "Add Washington HB 1960 to my first list.", "add Washington HB 1960 to that list", "Please add Washington HB 1960 to it"]) {
      expect(followup(q, list)).toEqual(list);
      expect(listProposal(q, list, bill)?.args).toEqual({ workspace: "acme", list_id: "l1", bill_ids: ["b1"] });
    }
  });

  it("does not propose for another bill or a named list", () => {
    expect(listProposal("add Washington HB 1961 to the first one", list, bill)).toBeUndefined();
    expect(listProposal("add Washington HB 1960 to my Housing list", list, bill)).toBeUndefined();
  });
});
