// K-743: a done turn saves its question and answer; the next turn appends to the same thread; a
// stopped or failed turn saves nothing; and no body ever carries the model key.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { ChatWriter, messageBody, threadTitle, type SavedTurn } from "@/lib/assistant/client/history";

const CHECKS = {
  ok: true,
  nonEmpty: true,
  links: { checked: 1, unverified: [] },
  numbers: { checked: 2, missing: [] },
  voteWords: true,
};

const turn: SavedTurn = {
  question: "How did HB 1000 vote?",
  answer: "See [HB 1000](/bills/wa/2025-2026/hb-1000).",
  checks: CHECKS,
  steps: ["Step 1 of 20", "Read a roll call"],
  sources: [{ href: "/bills/wa/2025-2026/hb-1000", label: "/bills/wa/2025-2026/hb-1000" }],
  provider: "anthropic",
  model: "claude-haiku-5-5",
  mode: "byok",
};

type Call = { url: string; method: string; body: Record<string, unknown> | null };

function stub(): { calls: Call[]; fetcher: typeof fetch; id: string } {
  const calls: Call[] = [];
  const id = "11111111-1111-4111-8111-111111111111";
  const fetcher = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls.push({
      url,
      method: init?.method ?? "GET",
      body: typeof init?.body === "string" ? (JSON.parse(init.body) as Record<string, unknown>) : null,
    });
    return Response.json(url === "/api/assistant/threads" ? { id, saved: 2 } : { id: crypto.randomUUID() });
  }) as typeof fetch;
  return { calls, fetcher, id };
}

async function save(writer: ChatWriter, fetcher: typeof fetch, saved: SavedTurn = turn, workspaceId: string | null = null) {
  return writer.save(fetcher, saved, { workspaceId, clientId: null });
}

describe("saving a done turn", () => {
  it("creates one thread from the first question, with the question and the answer in it", async () => {
    const { calls, fetcher, id } = stub();
    const writer = new ChatWriter();
    const sent = () => calls[0]!.body!.messages as unknown[];
    await expect(save(writer, fetcher)).resolves.toBe(true);

    expect(calls.map((call) => `${call.method} ${call.url}`)).toEqual([
      "POST /api/assistant/threads",
    ]);
    expect(calls[0]!.body).toMatchObject({ title: turn.question, workspaceId: null });
    expect(sent()).toHaveLength(2);
    expect(sent()[0]).toMatchObject({ role: "user", body: turn.question, steps: [], sources: [], checks: null });
    expect(sent()[1]).toMatchObject({
      role: "assistant",
      body: turn.answer,
      sources: turn.sources,
      steps: turn.steps,
      checks: CHECKS,
      provider: "anthropic",
      model: turn.model,
      mode: "byok",
    });
    expect(writer.threadId).toBe(id);
  });

  it("appends the second turn to the same thread, with no second create", async () => {
    const { calls, fetcher, id } = stub();
    const writer = new ChatWriter();
    await save(writer, fetcher);
    await save(writer, fetcher, { ...turn, question: "And the Senate?", answer: "It passed." });

    expect(calls.filter((call) => call.url === "/api/assistant/threads")).toHaveLength(1);
    expect(calls.filter((call) => call.url === `/api/assistant/threads/${id}/messages`)).toHaveLength(1);
    expect(calls[1]!.body).toMatchObject({ messages: [{ role: "user", body: "And the Senate?" }, { role: "assistant", body: "It passed." }] });
  });

  it("saves nothing when the turn stopped or failed", () => {
    // The drawer calls writer.save only inside its done branch; the stopped and error branches
    // return before it. Both orders are pinned so a later change cannot move the save above them.
    const source = readFileSync(join(__dirname, "..", "lib/assistant/client/run.ts"), "utf8");
    const done = source.indexOf('if (outcome.status === "done")');
    const saveCall = source.indexOf("writer.save(");
    const stopped = source.indexOf('outcome.status === "stopped"');
    const error = source.indexOf("const shown = outcome.error;");
    expect(source.indexOf("if (blocksComposer(shown))")).toBeGreaterThan(error);
    expect(source.slice(stopped, error)).not.toContain("writer.save(");
    expect(done).toBeGreaterThan(-1);
    expect(saveCall).toBeGreaterThan(done);
    expect(stopped).toBeGreaterThan(saveCall);
    expect(error).toBeGreaterThan(saveCall);
  });

  it("never puts the model key in a body", async () => {
    const key = "sk-SENTINEL-do-not-save";
    const { calls, fetcher } = stub();
    await save(new ChatWriter(), fetcher);
    for (const call of calls) expect(JSON.stringify(call.body)).not.toContain(key);
    expect(Object.keys(messageBody("user", turn, turn.question, [], [], null))).not.toContain("key");
  });

  it("reports a failed create as false and stays ready to try again", async () => {
    const fetcher = (async () => new Response("{}", { status: 403 })) as typeof fetch;
    const writer = new ChatWriter();
    await expect(save(writer, fetcher)).resolves.toBe(false);
    expect(writer.threadId).toBeNull();
  });

  it("sends the workspace id only when the page passes one", async () => {
    const { calls, fetcher } = stub();
    const workspaceId = "22222222-2222-4222-8222-222222222222";
    await save(new ChatWriter(), fetcher, turn, workspaceId);
    expect(calls[0]!.body).toMatchObject({ workspaceId });
  });
});

describe("the first question as a title", () => {
  it("trims it and cuts it at 60 characters", () => {
    expect(threadTitle("  How did HB 1000 vote?  ")).toBe("How did HB 1000 vote?");
    const title = threadTitle("a".repeat(150));
    expect(title).toHaveLength(60);
    expect(title.endsWith("…")).toBe(true);
  });
});
