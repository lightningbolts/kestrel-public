// K-1052 (decision 0920): a law page opened a second time reads no page data from the database, on
// any build, and a load, a new count, or a changed bill is read again.
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import type { Client } from "pg";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { admin, cleanup, makeCore, tag, type Core } from "./fixtures";
import { cloudflare, counting, deploy, edge, later, nextCache, worker } from "./k1052-harness";

vi.mock("@opennextjs/cloudflare", () => cloudflare());
vi.mock("next/cache", () => nextCache());
vi.mock("next/headers", () => ({ cookies: async () => ({ get: () => undefined, getAll: () => [] }), headers: async () => new Headers() }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: () => {}, replace: () => {}, refresh: () => {}, prefetch: () => {} }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/law",
  notFound: () => {
    throw new Error("NOT_FOUND");
  },
  permanentRedirect: (to: string) => {
    throw new Error(`REDIRECT ${to}`);
  },
}));
vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => null }));

const Part = await import("@/app/(public)/law/[state]/[cite]/page");
const Root = await import("@/app/(public)/law/[state]/page");
const { statutePath } = await import("@/lib/data/statutes");
const { SHAPES } = await import("@/lib/kept");

const t = tag();
const ADAPTER = `k1052-${t}`;
const LONG = "The text of the law, as the source prints it. ".repeat(120);
let core: Core;
let c: Client;
let session: string;
let abbr: string;

type Query = Record<string, string>;
/** Each opening is its own request: what one request read is not remembered for the next. */
const request = () => {
  if (worker.ctx) worker.ctx = {};
};
async function open(cite: string, query: Query = {}): Promise<string> {
  request();
  const slug = statutePath(abbr, cite, "ZZ").split("/").pop()!;
  const props = () => ({ params: Promise.resolve({ state: abbr, cite: slug }), searchParams: Promise.resolve(query) });
  const meta = await Part.generateMetadata(props());
  const page = (await (Part.default as unknown as (p: object) => Promise<ReactNode>)(props())) as ReactNode;
  return `${String(meta.title)}\n${renderToStaticMarkup(page)}`;
}
async function openRoot(query: Query = {}): Promise<string> {
  request();
  const props = { params: Promise.resolve({ state: abbr }), searchParams: Promise.resolve(query) };
  return renderToStaticMarkup((await (Root.default as unknown as (p: object) => Promise<ReactNode>)(props)) as ReactNode);
}
const finishLoad = (counts: Record<string, number> = { fetched: 1, statutes_changed: 1 }, status = "succeeded") =>
  c.query(
    `insert into ingest.runs (adapter, jurisdiction_id, kind, status, started_at, finished_at, code_version, counts)
     values ($1, $2, 'live', $4, clock_timestamp(), clock_timestamp(), 't', $3)`,
    [ADAPTER, core.jurisdictionId, JSON.stringify(counts), status],
  );
const setText = (cite: string, body: string, asOf: string) =>
  c.query(
    `insert into core.statutes (jurisdiction_id, cite, title, body, as_of, url, sha256)
     values ($1, $2, 'T', $3, $4, 'https://x.test', '\\x00')`,
    [core.jurisdictionId, cite, body, asOf],
  );

beforeAll(async () => {
  core = await makeCore(t);
  abbr = core.abbr;
  c = await admin();
  const j = core.jurisdictionId;
  session = (await c.query<{ id: string }>("select id from core.sessions where jurisdiction_id = $1", [j])).rows[0]!.id;
  await c.query(
    `insert into core.statute_codes (abbr, jurisdiction_id, name, short, prefix, source, time_zone, home_url, slug_prefix, section_count)
     values ($1, $2, 'Test Code', 'TC', 'Z', $3, 'America/New_York', 'https://x.test', 'ZZ', 3)`,
    [abbr, j, ADAPTER],
  );
  for (const [cite, level, parent] of [
    ["Z 1", "title", null],
    ["Z 1 ch. 1", "chapter", "Z 1"],
    ["Z 1.1", "section", "Z 1 ch. 1"],
    ["Z 1.2", "section", "Z 1 ch. 1"],
    ["Z 1.3", "section", "Z 1 ch. 1"],
  ] as const) {
    await c.query(
      `insert into core.statute_nodes (jurisdiction_id, cite, level, parent_cite, sort_key, heading, source_url, official_url)
       values ($1, $2, $3, $4, $2, 'Heading of ' || $2, 'https://x.test', 'https://x.test')`,
      [j, cite, level, parent],
    );
  }
  for (const cite of ["Z 1.1", "Z 1.2", "Z 1.3"]) await setText(cite, `${LONG} First words of ${cite}.`, "2026-01-01");
  // Section 1.2 has a bill; 1.1 and 1.3 have none.
  const s = await c.query<{ id: string }>(
    `insert into core.bill_version_sections (version_id, ordinal, heading, change_kind, body, char_start, char_end)
     values ($1, 1, 'Sec. 1.', 'amend', 'Sec. 1.', 0, 7) returning id`,
    [core.versionId],
  );
  await c.query(
    `insert into core.statute_bill_links (jurisdiction_id, cite, kind, bill_id, version_id, section_id, ancestors)
     values ($1, 'Z 1.2', 'amends', $2, $3, $4, '{Z 1 ch. 1,Z 1}')`,
    [j, core.bills[0]!.id, core.versionId, s.rows[0]!.id],
  );
  await c.query("insert into core.statute_code_bills (jurisdiction_id, bill_id, session_id) values ($1, $2, $3)", [j, core.bills[0]!.id, session]);
  for (const cite of ["Z 1.2", "Z 1 ch. 1", "Z 1"]) {
    await c.query("insert into core.statute_activity (jurisdiction_id, cite, session_id, bills, sections) values ($1, $2, $3, 1, 1)", [j, cite, session]);
  }
  await finishLoad();
});

afterAll(async () => {
  const j = core.jurisdictionId;
  for (const table of ["statute_activity", "statute_code_bills", "statute_bill_links", "statute_references", "statutes", "statute_nodes", "statute_codes"]) {
    await c.query(`delete from core.${table} where jurisdiction_id = $1`, [j]);
  }
  await c.query("delete from ingest.runs where adapter = $1", [ADAPTER]);
  await c.end();
  await cleanup(t);
});

beforeEach(() => {
  worker.ctx = {};
  worker.bucket.clear();
  edge.clear();
  worker.data.clear();
  later(60);
});

describe("a law page's second view, on the next build", () => {
  it.each([
    ["a section", () => open("Z 1.1")],
    ["a section with a bill", () => open("Z 1.2")],
    ["a chapter", () => open("Z 1 ch. 1")],
    ["a chapter's web", () => open("Z 1 ch. 1", { view: "web" })],
    ["a title's outline", () => open("Z 1", { view: "outline" })],
    ["the code's page", () => openRoot()],
  ])("%s: no statement at all", async (_name, view) => {
    const first = await counting(view);
    expect(first.statements.length).toBeGreaterThan(5);
    deploy();
    // Another page of the code is opened first, so the code's one small entry is there.
    await open("Z 1.3");
    const second = await counting(view);
    expect(second.statements).toEqual([]);
    expect(second.bytes).toBe(0);
    expect(second.value).toBe(first.value);
  });

  it("when it is the first page of the code on the build, reads only the code's versions", async () => {
    const first = await counting(() => open("Z 1.1"));
    deploy();
    const second = await counting(() => open("Z 1.1"));
    expect(second.statements.filter((s) => /core\.(statutes|statute_nodes|statute_references|statute_bill_links)\b/.test(s))).toEqual([]);
    expect(second.bytes).toBeLessThan(first.bytes / 2);
  });

  it("prints what a page read straight from the database prints", async () => {
    for (const view of [() => open("Z 1.2"), () => open("Z 1 ch. 1", { view: "web" }), () => openRoot({ view: "web" })]) {
      worker.ctx = {};
      await view();
      const held = await view();
      worker.ctx = null;
      worker.data.clear();
      expect(await view()).toBe(held);
    }
  });
});

describe("a section's calls to the store", () => {
  const calls = async (view: () => Promise<unknown>) => {
    worker.asked = [];
    await view();
    return worker.asked.filter((call) => call.includes("law")).sort();
  };
  const READS = ["read data/law-head-1", `read kept/law-base-${SHAPES["law-base"]}`, `read kept/law-linked-${SHAPES["law-linked"]}`];

  it("are three reads, and two writes on its first view alone", async () => {
    await open("Z 1.3"); // the code's own entries stand
    later(20);
    expect((await calls(() => open("Z 1.1"))).filter((c) => !c.endsWith("law-codes-v1"))).toEqual([
      ...READS,
      `write kept/law-base-${SHAPES["law-base"]}`,
      `write kept/law-linked-${SHAPES["law-linked"]}`,
    ]);
    later(20);
    expect((await calls(() => open("Z 1.1"))).filter((c) => !c.endsWith("law-codes-v1"))).toEqual(READS);
  });

  it("add no write when the bills were checked", async () => {
    await open("Z 1.1");
    later(310);
    await open("Z 1.3");
    later(20);
    expect((await calls(() => open("Z 1.1"))).filter((c) => c.startsWith("write kept"))).toEqual([]);
  });
});

describe("a page after its data changed", () => {
  it("shows a loaded text at once when the code's versions are read again, never the old text under the new time", async () => {
    expect(await open("Z 1.1")).toContain("First words of Z 1.1.");
    await setText("Z 1.1", "Second words.", "2026-02-02");
    await finishLoad();
    later(601); // the oldest the code's versions are served
    const after = await open("Z 1.1");
    expect(after).toContain("Second words.");
    expect(after).toContain("earlier texts on file");
    expect(after).not.toContain("First words");
  });

  it("re-reads nothing after the daily links step, which moves only the code's row", async () => {
    await open("Z 1.1");
    await c.query("update core.statute_codes set loaded_at = clock_timestamp() where abbr = $1", [abbr]);
    deploy();
    const again = await counting(() => open("Z 1.1"));
    expect(again.statements.filter((s) => /core\.(statutes|statute_nodes)\b/.test(s))).toEqual([]);
  });

  it.each([
    ["nothing after a weekly load that changed nothing", { fetched: 3, files_unchanged: 9, statutes_unchanged: 9, statutes_added: 0, rcw_published: 20261201, walk_complete: 1 }, "succeeded", 0],
    ["the text after a load with a counter this page does not know", { fetched: 3, sections_moved: 1 }, "succeeded", 1],
    ["the text after a load that failed part way", { fetched: 3 }, "failed", 1],
  ])("re-reads %s", async (_name, counts, status, reads) => {
    await open("Z 1.1");
    await finishLoad(counts, status);
    deploy();
    const again = await counting(() => open("Z 1.1"));
    expect(again.statements.filter((s) => /from core\.statutes\b/.test(s)).length > 0).toBe(reads > 0);
  });

  it.each([
    ["a section with a bill", "Z 1.2"],
    ["a section with none", "Z 1.1"],
    ["a chapter", "Z 1 ch. 1"],
  ])("asks one row about the bills of %s after five minutes", async (_name, cite) => {
    await open(cite);
    later(310);
    await open("Z 1.3"); // reads the code's entry again, so it is fresh below
    later(20);
    const check = await counting(() => open(cite));
    expect(check.statements).toHaveLength(1);
    expect(check.statements[0]).toContain("as stamp");
    expect(check.rows).toBe(1);
    // The check itself is remembered.
    expect((await counting(() => open(cite))).statements).toEqual([]);
  });

  it("shows a listed bill's new title", async () => {
    await open("Z 1.2");
    await c.query("update core.bills set title = 'A brand new title', changed_at = clock_timestamp() where id = $1", [core.bills[0]!.id]);
    later(310);
    expect(await open("Z 1.2")).toContain("A brand new title");
  });

  describe("whose linked bills come and go", () => {
    const title = async (bill: number) => (await c.query<{ title: string }>("select title from core.bills where id = $1", [core.bills[bill]!.id])).rows[0]!.title;
    // As the loader restores a bill: its removal is undone and `changed_at` moves (commit.py).
    const remove = (bill: number) => c.query("update core.bills set removed_at = clock_timestamp() where id = $1", [core.bills[bill]!.id]);
    const restore = (bill: number) => c.query("update core.bills set removed_at = null, changed_at = clock_timestamp() where id = $1", [core.bills[bill]!.id]);
    // Section 0 comes before the bill's own first section, so the page names it.
    const link = async (bill: number, versionId: string, label: string) => {
      const { rows } = await c.query<{ id: string }>(
        `insert into core.bill_version_sections (version_id, ordinal, heading, change_kind, body, char_start, char_end)
         values ($1, 0, $2, 'amend', 'Sec. 9.', 0, 7) returning id`,
        [versionId, label],
      );
      await c.query(
        `insert into core.statute_bill_links (jurisdiction_id, cite, kind, bill_id, version_id, section_id, ancestors)
         values ($1, 'Z 1.2', 'amends', $2, $3, $4, '{Z 1 ch. 1,Z 1}')`,
        [core.jurisdictionId, core.bills[bill]!.id, versionId, rows[0]!.id],
      );
      return rows[0]!.id;
    };
    const PAGES = [
      ["a section", () => open("Z 1.2"), 310],
      // A larger part and the code's page learn of it from the code's versions, ten minutes old at most.
      ["a chapter", () => open("Z 1 ch. 1"), 601],
      ["the code's page", () => openRoot(), 601],
    ] as const;

    it.each(PAGES)("%s: its only bill, removed and later restored, is back", async (_name, view, wait) => {
      const name = await title(0);
      expect(await view()).toContain(name);
      try {
        await remove(0);
        later(601);
        expect(await view()).not.toContain(name);
      } finally {
        await restore(0);
      }
      later(wait);
      expect(await view()).toContain(name);
    });

    it.each(PAGES)("%s: one of its two bills, removed and later restored, is back", async (_name, view, wait) => {
      const { rows } = await c.query<{ id: string }>(
        `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)
         values ($1, 'k1052', 'Original', 1, 'https://example.test/hb2.pdf') returning id`,
        [core.bills[1]!.id],
      );
      await link(1, rows[0]!.id, "Sec. 9.");
      await c.query("insert into core.statute_code_bills (jurisdiction_id, bill_id, session_id) values ($1, $2, $3)", [core.jurisdictionId, core.bills[1]!.id, session]);
      try {
        const [stays, goes] = [await title(0), await title(1)];
        await remove(1);
        const without = await view();
        expect(without).toContain(stays);
        expect(without).not.toContain(goes);
        await restore(1);
        later(wait);
        const both = await view();
        expect(both).toContain(stays);
        expect(both).toContain(goes);
      } finally {
        await restore(1);
        await c.query("delete from core.statute_code_bills where bill_id = $1", [core.bills[1]!.id]);
        await c.query("delete from core.bill_versions where id = $1", [rows[0]!.id]);
      }
    });

    it("shows a section's link again after its bill's text was replaced, though no count moved", async () => {
      const id = await link(0, core.versionId, "The old words");
      expect(await open("Z 1.2")).toContain("The old words");
      // Replacing a version's sections drops their links until the next links step.
      await c.query("delete from core.bill_version_sections where id = $1", [id]);
      later(310);
      expect(await open("Z 1.2")).not.toContain("The old words");
      const next = await link(0, core.versionId, "The new words");
      later(310);
      const back = await open("Z 1.2");
      await c.query("delete from core.bill_version_sections where id = $1", [next]);
      expect(back).toContain("The new words");
    });

    it("reads a chapter's list again after a day, for a link that no count shows", async () => {
      await open("Z 1 ch. 1");
      const id = await link(0, core.versionId, "Sec. 9.");
      await c.query("update core.statute_bill_links set kind = 'repeals' where section_id = $1", [id]);
      later(86_401);
      const read = await counting(() => open("Z 1 ch. 1"));
      await c.query("delete from core.bill_version_sections where id = $1", [id]);
      expect(read.statements.some((s) => s.includes("core.statute_bill_links"))).toBe(true);
    });

    it.each(PAGES)("%s: shows a last action that the daily restage moved without `changed_at`", async (_name, view, wait) => {
      const day = async () => (await c.query<{ on: string }>("select last_action_on::text as on from core.bills where id = $1", [core.bills[0]!.id])).rows[0]!.on;
      const was = await day();
      const before = await view();
      await c.query("update core.bills set last_action_on = '2027-02-13' where id = $1", [core.bills[0]!.id]);
      try {
        later(wait);
        expect(await view()).not.toBe(before);
      } finally {
        await c.query("update core.bills set last_action_on = $2 where id = $1", [core.bills[0]!.id, was]);
      }
    });
  });

  it("drops a bill count that the rollup removed", async () => {
    const count = (html: string) => (html.match(/1 bill\b/g) ?? []).length;
    const before = count(await open("Z 1 ch. 1", { view: "outline" }));
    expect(before).toBeGreaterThan(0);
    await c.query("delete from core.statute_activity where jurisdiction_id = $1 and cite = 'Z 1.2'", [core.jurisdictionId]);
    later(601);
    const after = await open("Z 1 ch. 1", { view: "outline" });
    expect(count(after)).toBeLessThan(before);
    await c.query("insert into core.statute_activity (jurisdiction_id, cite, session_id, bills, sections) values ($1, 'Z 1.2', $2, 1, 1)", [core.jurisdictionId, session]);
  });

  it("still opens from its entry while the database is away, and keeps no 404", async () => {
    const first = await open("Z 1.1");
    await expect(open("Z 9.9")).rejects.toThrow("NOT_FOUND");
    expect(edge.size).toBeGreaterThan(0);
    expect([...edge.values()].some((v) => v.text.includes("Z 9.9"))).toBe(false);
    expect(worker.bucket.size).toBe(0);
    const url = process.env.KESTREL_WEB_DATABASE_URL;
    process.env.KESTREL_WEB_DATABASE_URL = "postgres://nobody:x@localhost:1/none";
    try {
      expect(await open("Z 1.1")).toBe(first);
    } finally {
      process.env.KESTREL_WEB_DATABASE_URL = url;
    }
  });
});
