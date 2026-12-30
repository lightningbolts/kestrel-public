// K-1052 (decision 0920): the first search for a topic. Counting one common word was the page's
// slowest read, and it was made again for each set of filters and again when the word was opened.
import type { Client } from "pg";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { billsQuery, type TopicPart } from "@/lib/topics/interpret";
import { admin, cleanup, makeCore, tag, type Core } from "./fixtures";
import { cloudflare, counting, deploy, later, nextCache, worker } from "./k1052-harness";

vi.mock("@opennextjs/cloudflare", () => cloudflare());
vi.mock("next/cache", () => nextCache());

const { publicConnection } = await import("@/lib/cache");
const { withPublic } = await import("@/lib/data/public");
const { topicCube, topicHeadings } = await import("@/lib/data/topicCompare");
const { readCube, readFulltext, readPartCounts } = await import("@/lib/topics/reads");

const t = tag();
const word = `insur${t}`;
let core: Core;
let c: Client;

beforeAll(async () => {
  core = await makeCore(t);
  c = await admin();
  // A topic is counted over legislatures; the shared fixture is a city.
  await c.query("update core.jurisdictions set kind = 'territory' where id = $1", [core.jurisdictionId]);
  await c.query("update core.bills set title = title || $1 where id = any($2::uuid[])", [` ${word}`, core.bills.map((b) => b.id)]);
});
afterAll(async () => {
  await c.end();
  await cleanup(t);
});
beforeEach(() => {
  worker.ctx = {};
  worker.bucket.clear();
  worker.data.clear();
  later(60);
});

const part: TopicPart = { key: word, label: word, terms: [word], headings: [word], local: false, curated: false };
const page = async <T,>(work: (on: ReturnType<typeof publicConnection>) => Promise<T>) => {
  worker.ctx = {};
  const on = publicConnection();
  try {
    return await work(on);
  } finally {
    await on.close();
  }
};
const counts = (statements: string[]) => statements.filter((s) => s.includes("b.search @@"));

describe("a topic's wider words", () => {
  it("are counted once, whatever the filters, and not again when the word is opened", async () => {
    const all = await counting(() => page((on) => readPartCounts([part], {}, on)));
    expect(all.value![0]!.bills).toBe(core.bills.length);
    expect(counts(all.statements)).toHaveLength(1);
    const none = await counting(() => page((on) => readPartCounts([part], { window: "1999-2000" }, on)));
    expect(none.value![0]!.bills).toBe(0);
    expect(none.statements).toEqual([]);
    const opened = await counting(() => page((on) => readCube(billsQuery([part]), on)));
    expect(opened.value.kind).toBe("ok");
    expect(opened.statements).toEqual([]);
  });
});

describe("the text search's window dates", () => {
  const topic = { parts: [part], bills: word, headings: word } as unknown as Parameters<typeof readFulltext>[0];
  const walks = (statements: string[]) => statements.filter((s) => s.startsWith("with x as (select websearch_to_tsquery"));
  it("outlive a deploy", async () => {
    // One walk finds the dates of every window; the other parses the reader's words.
    expect(walks((await counting(() => page((on) => readFulltext(topic, on)))).statements)).toHaveLength(2);
    deploy();
    const again = await counting(() => page((on) => readFulltext(topic, on)));
    expect(again.value.kind).toBe("ok");
    expect(walks(again.statements)).toHaveLength(1);
  });
});

describe("the topic counts", () => {
  it("ask for their table pages ahead, for their own transaction only", async () => {
    const setting = async (client: { query: (q: string) => Promise<{ rows: unknown[] }> }) =>
      ((await client.query("show effective_io_concurrency")).rows[0] as { effective_io_concurrency: string }).effective_io_concurrency;
    const before = await withPublic((client) => setting(client));
    expect(await withPublic(async (client) => (await topicCube(client, word), setting(client)))).toBe("64");
    expect(await withPublic(async (client) => (await topicHeadings(client, word), setting(client)))).toBe("64");
    expect(await withPublic((client) => setting(client))).toBe(before);
  });
});
