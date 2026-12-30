// K-1141 (decision 0954): the sitemap index and its files. Everything is written in one transaction
// that is rolled back, and read in it as the web role, so the rows never reach another test file.
import type { Client } from "pg";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { cloudflare, counting, edge, later, nextCache, worker } from "./k1052-harness";
import { admin } from "./fixtures";

const on = vi.hoisted(() => ({ client: null as unknown, fail: false }));
vi.mock("@opennextjs/cloudflare", () => cloudflare());
vi.mock("next/cache", () => nextCache());
vi.mock("@/lib/data/public", async (orig) => ({
  ...(await orig<object>()),
  withPublic: async (fn: (client: unknown) => unknown) => {
    if (on.fail) throw new Error("the database is away");
    return fn(on.client);
  },
}));

const { readFile, readFiles, sitemapFile, sitemapFiles, SITEMAP_STEP, URLS_PER_FILE } = await import("@/lib/data/sitemap");
const { currentSession } = await import("@/lib/data/public");
const { indexXml, urlsetXml } = await import("@/lib/sitemapXml");
const { SITEMAP_PATHS } = await import("@/lib/site");
const { slowCrawler } = await import("@/lib/crawlers");
const { checkVisit } = await import("@/lib/visitCheck");
const { isPublicPath } = await import("@/lib/route");
const index = await import("@/app/sitemap.xml/route");
const file = await import("@/app/sitemaps/[file]/route");

const JID = "ocd-jurisdiction/test:k1141/government";
const BILLS = URLS_PER_FILE + 3;
const open = (name: string) => file.GET(new Request(`https://kestrel.test/sitemaps/${name}`), { params: Promise.resolve({ file: name }) });
const locs = (xml: string) => [...xml.matchAll(/<loc>([^<]*)<\/loc>/g)].map((m) => m[1]!);
let c: Client;
let people: string[];
let committees: string[];

beforeAll(async () => {
  c = await admin();
  on.client = c;
  await c.query("begin");
  await c.query(
    `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
     values ($1, 'territory', 'Test place', 'zz', 'America/Los_Angeles', 'Test Legislature')`,
    [JID],
  );
  await c.query("insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats) values ('k1141-lower', $1, 'lower', 'House', 'Representative', 9)", [JID]);
  const session = async (identifier: string, start: string | null, parent: string | null = null, kind = "biennium") =>
    (
      await c.query<{ id: string }>(
        `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date, parent_id)
         values ($1, $2, $2, $3, true, $4, $5) returning id`,
        [JID, identifier, kind, start, parent],
      )
    ).rows[0]!.id;
  const old = await session("2023-2024", "2023-01-09");
  const now = await session("2025-2026", null);
  const special = await session("2025-2026 Special Session 1", "2025-06-01", now, "special");
  const bills = (id: string, count: number) =>
    c.query(
      `insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier, title, stage, content_hash, changed_at)
       select $1, $2, 'HB', n, 'HB ' || n, 'A bill', 'introduced', '\\x00', timestamptz '2026-12-01 08:30:15.25+00' from generate_series(1, $3::int) n`,
      [JID, id, count],
    );
  await bills(old, 2);
  await bills(now, BILLS - 1);
  await bills(special, 1);
  await c.query("update core.bills set removed_at = now() where session_id = $1 and base_number = 7", [now]);
  await c.query("update core.bills set changed_at = '2026-12-20T01:02:03Z' where session_id = $1 and base_number = 2", [now]);
  const person = async (name: string, end: string | null) => {
    const { id } = (await c.query<{ id: string }>("insert into core.people (full_name, sort_name) values ($1, $1) returning id", [name])).rows[0]!;
    await c.query("insert into core.person_roles (person_id, chamber_id, party, start_date, end_date) values ($1, 'k1141-lower', 'Independent', '2021-01-01', $2)", [id, end]);
    return id;
  };
  people = [await person("In Office", null), await person("Out Of Office", "2023-01-01")];
  const committee = async (name: string, active: boolean, member: string | null) => {
    const { id } = (await c.query<{ id: string }>("insert into core.committees (jurisdiction_id, name, active) values ($1, $2, $3) returning id", [JID, name, active])).rows[0]!;
    if (member) await c.query("insert into core.committee_members (committee_id, person_id, session_id) values ($1, $2, $3)", [id, member, now]);
    return id;
  };
  committees = [await committee("Sits", true, people[0]!), await committee("Ended", false, people[0]!), await committee("Empty", true, null)];
  await c.query("set local role kestrel_web");
}, 60_000);

afterAll(async () => {
  await c.query("rollback");
  await c.end();
});

beforeEach(() => {
  worker.ctx = {};
  worker.bucket.clear();
  edge.clear();
  worker.asked.length = 0;
  on.fail = false;
});

describe("paging", () => {
  it("splits the current session, with its special sessions, into files that hold each bill once", async () => {
    expect((await currentSession(c, JID))?.identifier).toBe("2025-2026");
    const names = (await readFiles(c, 2)).filter((n) => n.startsWith("bills-zz-"));
    expect(names).toEqual(["bills-zz-1.xml", "bills-zz-2.xml"]);
    const [first, second] = [(await readFile(c, names[0]!))!, (await readFile(c, names[1]!))!];
    expect(first).toHaveLength(URLS_PER_FILE);
    const all = [...first, ...second];
    expect(all).toHaveLength(BILLS - 1); // one was removed
    expect(new Set(all.map(([path]) => path)).size).toBe(all.length);
    const paths = all.map(([path]) => path);
    expect(paths[0]).toBe("/bills/zz/2025-2026/hb-1");
    expect(paths).toContain("/bills/zz/2025-2026%20Special%20Session%201/hb-1");
    expect(paths).not.toContain("/bills/zz/2025-2026/hb-7");
    expect(paths.some((p) => p.includes("2023-2024"))).toBe(false);
    expect(await readFile(c, "bills-zz-3.xml")).toEqual([]);
  });

  it("dates a bill by changed_at, and claims no date for a person or committee", async () => {
    const bills = new Map((await readFile(c, "bills-zz-1.xml"))!);
    expect(bills.get("/bills/zz/2025-2026/hb-1")).toBe("2026-12-01T08:30:15Z");
    expect(bills.get("/bills/zz/2025-2026/hb-2")).toBe("2026-12-20T01:02:03Z");
    const every = async (kind: string) => {
      const names = (await readFiles(c, 4)).filter((n) => n.startsWith(kind));
      return new Map((await Promise.all(names.map((n) => readFile(c, n)))).flatMap((e) => e!));
    };
    const [who, groups] = [await every("people"), await every("committees")];
    expect(who.get(`/people/${people[0]}`)).toBeNull();
    expect(who.has(`/people/${people[1]}`)).toBe(false);
    expect(groups.get(`/committees/${committees[0]}`)).toBeNull();
    expect(groups.has(`/committees/${committees[1]}`)).toBe(false);
    expect(groups.has(`/committees/${committees[2]}`)).toBe(false);
  });

  it("adds one kind at each step", async () => {
    expect(await readFiles(c, 0)).toEqual([]);
    const kinds = async (step: number) => new Set((await readFiles(c, step)).map((n) => n.replace(/-\d+\.xml$/, "")));
    expect([...(await kinds(1))].filter((k) => !["bills-us", "bills-wa"].includes(k))).toEqual([]);
    expect(await kinds(2)).toContain("bills-zz");
    expect(await kinds(2)).not.toContain("people");
    expect(await kinds(3)).toContain("people");
    expect(await kinds(3)).not.toContain("committees");
    expect(await kinds(4)).toContain("committees");
  });
});

describe("the day's copy", () => {
  it("asks the database once a day, however often a file is opened", async () => {
    const day = await counting(() => sitemapFile("bills-zz-1.xml", 2));
    expect(day.statements).toHaveLength(2); // the list of files, and this file
    expect(day.value).toHaveLength(URLS_PER_FILE);
    later(23 * 3600);
    const again = await counting(() => Promise.all(Array.from({ length: 5 }, () => sitemapFile("bills-zz-1.xml", 2))));
    expect(again.statements).toEqual([]);
    expect(again.value[4]).toEqual(day.value);
    later(2 * 3600);
    expect((await counting(() => sitemapFile("bills-zz-1.xml", 2))).statements).toHaveLength(2);
  });

  it("answers an unlisted or made-up name without reading a file", async () => {
    await sitemapFiles(2);
    for (const name of ["bills-zz-3.xml", "bills-zz-9999.xml", "people-1.xml", "bills-zz-0.xml", "bills-ZZ-1.xml", "x.xml", "../bills-zz-1.xml"]) {
      const asked = await counting(() => sitemapFile(name, 2));
      expect(asked.value, name).toBeNull();
      expect(asked.statements, name).toEqual([]);
    }
  });

  it("serves yesterday's copy when the database is away, and asks a crawler to come back when there is none", async () => {
    const held = await sitemapFile("bills-zz-2.xml", 2);
    later(25 * 3600);
    on.fail = true;
    expect(await sitemapFile("bills-zz-2.xml", 2)).toEqual(held);
    worker.bucket.clear();
    const res = await open("bills-us-1.xml");
    expect(res.status).toBe(503);
    expect(res.headers.get("retry-after")).toBe("3600");
    expect(locs(await (await index.GET()).text()).at(0)).toMatch(/\/sitemaps\/pages\.xml$/);
  });
});

describe("the documents", () => {
  it("serves an index that names the section pages first, then the files of this step", async () => {
    const res = await index.GET();
    expect(res.headers.get("content-type")).toBe("application/xml; charset=utf-8");
    const names = locs(await res.text()).map((l) => new URL(l).pathname);
    expect(names).toEqual(["/sitemaps/pages.xml", ...(await sitemapFiles(SITEMAP_STEP)).map((n) => `/sitemaps/${n}`)]);
    const pages = await (await open("pages.xml")).text();
    expect(locs(pages).map((l) => new URL(l).pathname)).toEqual([...SITEMAP_PATHS]);
    expect((await open("nothing.xml")).status).toBe(404);
  });

  it("escapes addresses, and keeps a full file far under the 50 MB and 50,000 address limits", async () => {
    expect(indexXml("https://k.test", ["a&b.xml"])).toContain("<loc>https://k.test/sitemaps/a&amp;b.xml</loc>");
    expect(urlsetXml("https://k.test", [["/x?a=1&b='2'", null]])).toContain("<url><loc>https://k.test/x?a=1&amp;b=&apos;2&apos;</loc></url>");
    const xml = urlsetXml("https://kestrel.joinclick.co", (await readFile(c, "bills-zz-1.xml"))!);
    expect(xml).toMatch(/^<\?xml version="1.0" encoding="UTF-8"\?>\n<urlset xmlns="http:\/\/www.sitemaps.org\/schemas\/sitemap\/0.9">/);
    expect(xml.length).toBeLessThan(2_000_000);
    expect(URLS_PER_FILE).toBeLessThanOrEqual(50_000);
  });
});

describe("a crawler with no cookies", () => {
  /** Cloudflare's cache when every crawler has already had its turn. */
  const noTurnLeft = { match: async () => new Response("1"), put: async () => {} } as unknown as Cache;
  const ask = (path: string, category?: string, ua = "") =>
    Object.assign(new Request(`https://kestrel.test${path}`, { headers: { "user-agent": ua } }), category ? { cf: { verifiedBotCategory: category } } : {});

  it("reaches every kind of listed page when Cloudflare has verified it as a search engine", async () => {
    const listed = [(await readFile(c, "bills-zz-1.xml"))![0]![0], (await readFile(c, "bills-zz-2.xml"))!.at(-1)![0], `/people/${people[0]}`, `/committees/${committees[0]}`];
    for (const path of ["/sitemap.xml", "/sitemaps/bills-us-1.xml", ...listed]) {
      expect(isPublicPath(path), path).toBe(true);
      const bot = ask(path, "Search Engine Crawler", "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)");
      expect(checkVisit(bot), path).toBeNull();
      expect(await slowCrawler(bot, noTurnLeft), path).toBeNull();
    }
    // A name alone opens no bill.
    expect(checkVisit(ask(listed[0]!, undefined, "Googlebot/2.1"))?.status).toBe(302);
  });

  it("reads the sitemap's files without them counting against an AI crawler's pages", async () => {
    const asAi = (path: string) => slowCrawler(ask(path, undefined, "PerplexityBot/1.0"), noTurnLeft);
    for (const path of ["/sitemap.xml", "/sitemaps/bills-us-1.xml"]) expect(await asAi(path), path).toBeNull();
    // The same crawler has to wait for a page.
    expect((await asAi(`/people/${people[0]}`))?.status).toBe(429);
  });
});
