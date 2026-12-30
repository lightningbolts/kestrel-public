// K-740: a draft or report proposal writes nothing. A stubbed provider calls both tools in one
// turn, the turn streams one card with a draft row and a report row, and every app.* table the
// actions would write stays unchanged, including ingest.jobs and app.audit_log.
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import type { ToolAdapter, ToolCall, ToolOutcome, ToolStreamArgs } from "@/lib/ai/providers/tools";
import { memoryKV } from "@/lib/mcp/kv";
import { memoryMcpLimiter } from "@/lib/mcp/oauth";
import { kvUsage } from "@/lib/mcp/usage";
import type { SharedRead } from "@/lib/mcp/tools";
import { inWorkspace } from "@/lib/db";
import { addBills, createList } from "@/lib/data/lists";
import { runTurn, type TurnEvent, type TurnRequestBody } from "@/lib/assistant/turn";
import type { AssistantToolDeps } from "@/lib/assistant/tools";
import { admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
const ORIGIN = "https://kestrel.test";
const NOW = Date.parse("2027-03-02T12:00:00Z");
let core: Core;
let owner: { id: string };
let slug: string;
let workspaceId: string;
let listId: string;

async function makeDraftable(versionId: string): Promise<void> {
  const c = await admin();
  try {
    const body = "The legislature finds that tenant protections are needed.";
    await c.query(
      `insert into core.bill_version_sections (version_id, ordinal, heading, body, char_start, char_end)
       values ($1, 1, 'Sec. 1.', $2, 0, $3)`,
      [versionId, body, body.length],
    );
    await c.query(
      `insert into core.bill_version_line_maps (version_id, pages, lines, char_starts, char_ends)
       values ($1, '{1}', '{1}', '{0}', array[$2::integer])`,
      [versionId, body.length],
    );
  } finally {
    await c.end();
  }
}

beforeAll(async () => {
  core = await makeCore(t);
  await makeDraftable(core.versionId);
  owner = await makeUser(t, "Owen");
  slug = `turn-${t}`;
  workspaceId = await makeWorkspace(owner.id, slug, "Turn test");
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = 'firm' where id = $1", [workspaceId]);
  } finally {
    await c.end();
  }
  await inWorkspace(owner.id, slug, async (tx) => {
    listId = await createList(tx, "Casework", null);
    await addBills(tx, listId, core.jurisdictionId, "HB 1");
  });
});

afterAll(async () => {
  await cleanup(t);
});

function tools(): AssistantToolDeps {
  const kv = memoryKV(() => NOW);
  return {
    userId: owner.id,
    tier: "firm",
    origin: ORIGIN,
    shared: (async () => {
      throw new Error("no shared read in this test");
    }) as unknown as SharedRead,
    kv,
    usage: kvUsage(kv, () => NOW),
    limiter: memoryMcpLimiter(() => NOW),
    dbBusy: async () => false,
    proposals: true,
  };
}

type Script = { outcome: ToolOutcome; text?: string };

function scripted(script: Script[]): ToolAdapter {
  return ((args: ToolStreamArgs) => {
    void args;
    const step = script.shift();
    if (!step) throw new Error("the script ran out");
    return (async function* () {
      return {
        outcome: step.outcome,
        text: step.text ?? ("text" in step.outcome ? step.outcome.text : ""),
        model: "stub-model",
        inputTokens: 1,
        outputTokens: 2,
        finishReason: "stop",
      };
    })();
  }) as ToolAdapter;
}

async function collect(adapter: ToolAdapter): Promise<TurnEvent[]> {
  const question: TurnRequestBody = {
    provider: "anthropic",
    model: "model",
    messages: [{ role: "user", text: "Start a draft and a report" }],
  };
  const events: TurnEvent[] = [];
  const generator = runTurn(question, {
    tools: tools(),
    provider: "anthropic",
    model: "model",
    key: "sk-SENTINEL-k740",
    generationId: "gen-1",
    startedAt: NOW,
    now: () => NOW,
    adapter,
  });
  let step = await generator.next();
  while (!step.done) {
    events.push(step.value);
    step = await generator.next();
  }
  return events;
}

const call = (id: string, name: string, args: Record<string, unknown> = {}): ToolCall => ({ id, name, args });

async function rowCounts(): Promise<Record<string, number>> {
  const c = await admin();
  try {
    const out: Record<string, number> = {};
    for (const table of ["amendment_drafts", "reports", "report_runs", "audit_log"]) {
      const r = await c.query<{ n: number }>(`select count(*)::int as n from app.${table} where workspace_id = $1`, [workspaceId]);
      out[table] = r.rows[0]!.n;
    }
    const jobs = await c.query<{ n: number }>(
      `select count(*)::int as n from ingest.jobs j
        where exists (select 1 from app.report_runs r where r.workspace_id = $1 and r.job_id = j.id)`,
      [workspaceId],
    );
    out.jobs = jobs.rows[0]!.n;
    return out;
  } finally {
    await c.end();
  }
}

describe("a draft or report proposal writes nothing", () => {
  it("streams one card with both rows and changes no app row or job", async () => {
    const before = await rowCounts();
    const adapter = scripted([
      {
        outcome: {
          toolCalls: [
            call("p1", "propose_draft", {
              workspace: slug,
              bill_id: core.bills[0]!.id,
              title: "Tenant protection amendment",
            }),
            call("p2", "propose_report", {
              workspace: slug,
              name: "Weekly client update",
              kind: "bill_status",
              format: "pdf",
            }),
          ],
        },
      },
      { outcome: { text: "Both are on a card for you to confirm." } },
    ]);

    const events = await collect(adapter);
    const cards = events.filter((event): event is Extract<TurnEvent, { type: "proposal" }> => event.type === "proposal");
    expect(cards).toHaveLength(1);
    expect(cards[0]!.workspace).toMatchObject({ id: workspaceId, name: "Turn test" });
    expect(cards[0]!.items.map((item) => item.kind)).toEqual(["draft", "report"]);
    expect(cards[0]!.items[0]!.args).toMatchObject({
      slug,
      billId: core.bills[0]!.id,
      versionId: core.versionId,
      title: "Tenant protection amendment",
    });
    // The New draft form has no starting-text field, so the card has none either.
    expect(cards[0]!.items[0]!.args).not.toHaveProperty("body");
    expect(cards[0]!.items[1]!.args).toMatchObject({ slug });
    expect(events.at(-1)?.type).toBe("done");
    expect(await rowCounts()).toEqual(before);
  });
});
