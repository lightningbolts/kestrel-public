// K-797: the on-device loop seeds the page subject's UUID into its first read, and a refusal's
// search instruction reaches the next prompt so the model can recover.
import type { JournalEntry } from "@/lib/assistant/journal";
import { describe, expect, it } from "vitest";
import {
  runOnDeviceTurn,
  type LanguageModelApi,
  type LanguageModelSession,
  type OnDeviceTool,
} from "@/lib/assistant/onDevice";
import type { AssistantSubject } from "@/lib/assistant/rules";

const UUID = "11111111-1111-4111-8111-111111111111";
const SUBJECT: AssistantSubject = { type: "bill", id: "wa/2025-26/HB-1960", title: "HB 1960" };

const TOOLS: OnDeviceTool[] = [
  { name: "get_bill_text", description: "Read bill text.", inputSchema: { type: "object", properties: {
    bill_id: { type: "string" }, version_id: { type: "string" }, max_chars: { type: "integer" }, start: { type: "integer" },
  } } },
  {
    name: "get_vote",
    description: "Read a roll call.",
    inputSchema: { type: "object", properties: { bill_id: { type: "string" }, vote_id: { type: "string" }, include_aye: { type: "boolean" } } },
  },
  {
    name: "search_bills",
    description: "Find bills by words or a bill number.",
    inputSchema: { type: "object", properties: { query: { type: "string" }, state: { type: "string" } } },
  },
  {
    name: "get_bill",
    description: "Read one bill.",
    inputSchema: { type: "object", properties: { bill_id: { type: "string" } } },
  },
];

type Stub = LanguageModelApi & { prompts: string[]; system: string };

/** A LanguageModel that answers each prompt from a script and records what it was sent. */
function stubModel(replies: string[]): Stub {
  const prompts: string[] = [];
  let system = "";
  return {
    prompts,
    get system() {
      return system;
    },
    availability: async () => "available",
    create: async (options = {}) => {
      system = options.initialPrompts?.[0]?.content ?? "";
      const session: LanguageModelSession = {
        prompt: async (input) => {
          prompts.push(input);
          const reply = replies.shift();
          if (reply === undefined) throw new Error("the script ran out");
          return reply;
        },
        destroy: () => undefined,
      };
      return session;
    },
  };
}

type RouteCall = { body: Record<string, unknown> };

const start = () => Response.json({ turn: "t1", tools: TOOLS });
const toolUse = (name: string, args: Record<string, unknown>) => JSON.stringify({ tool: name, args });
const answer = (text: string) => JSON.stringify({ answer: text });

function stubFetch(handler: (body: Record<string, unknown>) => Response): typeof fetch & { calls: RouteCall[] } {
  const calls: RouteCall[] = [];
  const f = (async (_input: RequestInfo | URL, init?: RequestInit) => {
    const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
    calls.push({ body });
    return handler(body);
  }) as typeof fetch & { calls: RouteCall[] };
  f.calls = calls;
  return f;
}

async function run(
  subject: AssistantSubject | null,
  replies: string[],
  fetcher: typeof fetch,
  question = "What happened to HB 1960?",
): Promise<{ system: string; prompts: string[]; result: Awaited<ReturnType<typeof runOnDeviceTurn>> }> {
  const model = stubModel(replies);
  const result = await runOnDeviceTurn(
    { question, subject },
    { languageModel: model, fetch: fetcher, origin: "https://kestrel.test" },
  );
  return { system: model.system, prompts: model.prompts, result };
}

describe("the on-device loop's first read", () => {
  it("reads both roll calls before asking for the answer, including names beyond a preview", async () => {
    const ids = ["22222222-2222-4222-8222-222222222222", "33333333-3333-4333-8333-333333333333"];
    const fetcher = stubFetch((body) => {
      if (body.start === true) return start();
      if (body.name === "get_bill") return Response.json({ result: { roll_calls: ids.map((vote_id) => ({ vote_id })) } });
      const members = Array.from({ length: 95 }, (_, i) => ({ name: "Member " + i, position: "Aye", district: i }));
      return Response.json({ result: { members: [...members, { name: "Lee", position: "Nay" }] } });
    });
    const model = stubModel([toolUse("get_bill", { bill_id: UUID }), answer("Lee voted Nay.")]);
    await runOnDeviceTurn(
      { question: "Who opposed it?", subject: { ...SUBJECT, id: UUID } },
      { languageModel: model, fetch: fetcher, origin: "https://kestrel.test" },
    );
    expect(fetcher.calls.slice(2).map(({ body }) => body)).toEqual(
      ids.map((vote_id) => ({ turn: "t1", name: "get_vote", args: { vote_id } })),
    );
    // Each vote names Lee twice: in its plain summary (K-822) and in names_by_position.
    expect(model.prompts[1]?.match(/Lee/g)).toHaveLength(4);
  });

  it("sends the subject's UUID when the model names the page", async () => {
    const fetcher = stubFetch((body) =>
      body.start === true ? start() : Response.json({ result: { identifier: "HB 1960" } }),
    );
    const { system, result } = await run({ ...SUBJECT, id: UUID }, [toolUse("get_bill", { bill_id: "HB 1960" }), answer("It moved.")], fetcher);

    expect(system).toContain("Pass this id to the matching tool (bill_id)");
    expect(fetcher.calls[1]!.body).toEqual({ turn: "t1", name: "get_bill", args: { bill_id: UUID } });
    expect(result).toMatchObject({ status: "done", answer: "It moved." });
  });

  it("passes a refusal's search instruction on, then reads the returned id", async () => {
    const fetcher = stubFetch((body) => {
      if (body.start === true) return start();
      const args = body.args as Record<string, unknown>;
      if (body.name === "get_bill" && args.bill_id === "HB 1960") {
        return Response.json({
          isError: true,
          message:
            "bill_id must be the id a Kestrel tool returned, not a name or a number. Call search_bills with the bill number or name first, then use the id it returns.",
        });
      }
      if (body.name === "search_bills") return Response.json({ result: { bills: [{ bill_id: UUID, identifier: "HB 1960" }] } });
      return Response.json({ result: { identifier: "HB 1960" } });
    });
    const { prompts, result } = await run(
      null,
      [
        toolUse("get_bill", { bill_id: "HB 1960" }),
        toolUse("search_bills", { query: "HB 1960" }),
        toolUse("get_bill", { bill_id: UUID }),
        answer("It moved."),
      ],
      fetcher,
    );

    expect(prompts[1]).toContain("search_bills");
    expect(fetcher.calls.map((call) => call.body.name).filter(Boolean)).toEqual(["get_bill", "search_bills", "get_bill"]);
    expect(result).toMatchObject({ status: "done", answer: "It moved." });
  });
});

describe("on-device failure circuit breaker", () => {
  it.each([true, false])("calls an always-failing tool at most twice, repeated=%s", async (repeat) => {
    const fetcher = stubFetch((body) => body.start === true ? start() : Response.json({ isError: true, message: "Record unavailable" }));
    const { result, prompts } = await run(null, [
      toolUse("get_bill", { bill_id: UUID }),
      toolUse("get_bill", { bill_id: repeat ? UUID : "22222222-2222-4222-8222-222222222222" }),
      answer("I could not check this bill."),
      // A question that names no bill: ids it never saw are only replaced when it names one (K-821).
    ], fetcher, "What happened to this bill?");
    expect(fetcher.calls.filter((c) => c.body.name)).toHaveLength(repeat ? 1 : 2);
    expect(result.status).toBe("done");
    expect(result.answer).toContain("Record unavailable");
    expect(prompts.at(-1)).toContain("Stop calling tools");
    if (repeat) expect(prompts.at(-1)).toContain("This call already failed: Record unavailable.");
  });
});

it("resolves a bill version label and caps text before sending the on-device request", async () => {
  const version = "22222222-2222-4222-8222-222222222222";
  const fetcher = stubFetch((body) => {
    if (body.start) return start();
    if (body.name === "get_bill") return Response.json({ result: { bill_id: UUID, identifier: "HB 1960",
      versions: [{ version_id: version, label: "engrossed", has_text: true }] } });
    expect(body.args).toEqual({ bill_id: UUID, version_id: version, max_chars: 4000 });
    return Response.json({ result: { text: "The bill text.", version_id: version } });
  });
  const { result, system } = await run({ ...SUBJECT, id: UUID }, [
    toolUse("get_bill", { bill_id: UUID }),
    toolUse("get_bill_text", { bill_id: UUID, version_id: "engrossed", max_chars: 20000 }),
    answer("The bill text."),
  ], fetcher);
  expect(result.status).toBe("done");
  expect(system).toContain("version_id must be UUIDs");
  expect(fetcher.calls.filter((c) => c.body.name === "get_bill_text")).toHaveLength(1);
});

it("recreates the on-device session with its conversation and never re-requests finished tools after reload", async () => {
  let checkpoint: JournalEntry[] = [];
  const fetcher = stubFetch((body) => body.start ? start() : Response.json({ result: { bill_id: UUID, identifier: "HB 1960" } }));
  const first = stubModel([toolUse("get_bill", { bill_id: UUID })]);
  const input = { question: "Read this bill", checkpointId: "browser-turn", subject: { ...SUBJECT, id: UUID } };
  const interrupted = await runOnDeviceTurn({ ...input, onCheckpoint: (entries) => { checkpoint = structuredClone(entries); } }, { languageModel: first, fetch: fetcher });
  expect(interrupted.status).toBe("failed");
  expect(checkpoint.map((entry) => entry.kind)).toEqual(["http", "model", "http"]);
  const creates: { role: string; content: string }[][] = [];
  const resumed = stubModel([answer("HB 1960 was read.")]);
  resumed.availability = async () => "downloading";
  const steps: number[] = [];
  const create = resumed.create;
  resumed.create = async (options) => { creates.push(options?.initialPrompts ?? []); return create(options); };
  const result = await runOnDeviceTurn({ ...input, checkpoint }, { languageModel: resumed, fetch: fetcher,
    onEvent: (event) => { if (event.type === "step") { steps.push(event.step); expect(event.maxSteps).toBe(500); } },
  });
  expect(result.status).toBe("done");
  expect(resumed.prompts).toHaveLength(1);
  expect(steps).toEqual([2]);
  expect(fetcher.calls).toHaveLength(2);
  expect(fetcher.calls[1]?.body.callId).toBe("step-1");
  expect(creates[0]?.some((message) => message.role === "assistant" && message.content.includes("get_bill"))).toBe(true);
  expect(resumed.prompts[0]).toContain("HB 1960");
});

it.each(["direct", "recover", "empty"])("K-800 on-device bill vote lookup (%s)", async (mode) => {
  const fetcher = stubFetch((body) => {
    if (body.start) return start();
    if ((body.args as Record<string, unknown>).vote_id) return Response.json({ isError: true, message: "Call get_vote with bill_id." });
    return Response.json({ result: { identifier: "HB 1960", roll_calls: mode === "empty" ? [] : [{ Nay: ["Lee"] }] } });
  });
  const model = stubModel([
    ...(mode === "recover" ? [toolUse("get_vote", { vote_id: "1960" }), answer("I cannot determine.")] : []),
    toolUse("get_vote", { bill_id: UUID }), answer(mode === "empty" ? "I cannot determine." : "Lee voted Nay."),
  ]);
  const result = await runOnDeviceTurn({ question: "Who voted against this bill?", subject: { ...SUBJECT, id: UUID } },
    { languageModel: model, fetch: fetcher });
  expect(model.system).toContain("bill_id=" + UUID);
  expect(fetcher.calls.at(-1)?.body).toMatchObject({ name: "get_vote", args: { bill_id: UUID } });
  if (mode === "recover") expect(model.prompts.join(" ")).toContain("Follow the tool's instruction, then answer.");
  if (mode !== "empty") expect(model.prompts.at(-1)).toContain("Lee");
  expect(result.answer).toBe(mode === "empty" ? "No recorded roll call for HB 1960 in Kestrel yet" : "Lee voted Nay.");
});

it("groups HB 1960 Nay voters without another model reply", async () => {
  const { billVotes, checkGroups, origin } = await import("./k801-fixture");
  const fetcher = stubFetch(body => body.start ? start() : Response.json({ result: billVotes }));
  const model = stubModel([toolUse("get_vote", { bill_id: UUID })]);
  const result = await runOnDeviceTurn({ question: "Who voted against this bill?", subject: { ...SUBJECT, id: UUID } },
    { languageModel: model, fetch: fetcher, origin });
  expect(model.system).toContain("newest first");
  expect(model.prompts).toHaveLength(1);
  checkGroups(result.answer!, result.checks!);
});

it("requests Aye names and limits a Senate question to that chamber", async () => {
  const { billVotes, origin } = await import("./k801-fixture");
  const roll_calls = billVotes.roll_calls.map(call => ({ ...call, Aye: [call.chamber === "Senate" ? "Lee" : "Kim"] }));
  const fetcher = stubFetch(body => body.start ? start() : Response.json({ result: { ...billVotes, roll_calls } }));
  const model = stubModel([toolUse("get_vote", { bill_id: UUID })]);
  const result = await runOnDeviceTurn({ question: "Who voted for this bill in the Senate?", subject: { ...SUBJECT, id: UUID } },
    { languageModel: model, fetch: fetcher, origin });
  expect(fetcher.calls.at(-1)?.body.args).toMatchObject({ include_aye: true });
  expect(result.answer).toContain("Aye: Lee");
  expect(result.answer).not.toMatch(/House|Kim|Adams/);
});
