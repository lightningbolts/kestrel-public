// K-34 search: query normalization, bill-number matching (AGENTS.md rule 6), the prefix text
// query, match highlighting, the public route, and the search reads against the local database.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  MAX_QUERY,
  MIN_QUERY,
  billKeys,
  highlight,
  likePattern,
  normalizeQuery,
  prefixTsQuery,
  resultHref,
} from "@/lib/search";
import { searchAll } from "@/lib/data/search";
import { GET } from "@/app/api/search/route";
import { PUBLIC_ROUTES, gate, isPublic, isPublicPath } from "@/lib/route";
import { LIMITS, memoryLimiter } from "@/lib/ratelimit";
import { admin, tag, webClient } from "./fixtures";

describe("normalizeQuery", () => {
  it("trims, collapses spaces, and drops control characters", () => {
    expect(normalizeQuery("  hb \t 1427\n")).toBe("hb 1427");
    expect(normalizeQuery("hou\u0000sing​")).toBe("housing");
  });

  it("folds full-width characters", () => {
    expect(normalizeQuery("ＨＢ１４２７")).toBe("HB1427");
  });

  it("caps the length", () => {
    const long = "a".repeat(500);
    expect(normalizeQuery(long)).toHaveLength(MAX_QUERY);
    expect(normalizeQuery(`${"word ".repeat(60)}`).length).toBeLessThanOrEqual(MAX_QUERY);
  });

  it("returns an empty string for nothing useful", () => {
    expect(normalizeQuery(null)).toBe("");
    expect(normalizeQuery(undefined)).toBe("");
    expect(normalizeQuery("   ")).toBe("");
    expect(MIN_QUERY).toBe(2);
  });
});

describe("billKeys", () => {
  it.each(["hb 1427", "HB1427", "HB 1427", "hb-1427", "H.B. 1427"])("reads %s as HB 1427", (q) => {
    expect(billKeys(q)).toContainEqual({ wa: true, billType: "HB", baseNumber: 1427 });
  });

  it.each(["ESSB 5001", "essb5001", "SSB 5001", "2SSB 5001", "E2SSB 5001"])(
    "drops the Washington version label from %s",
    (q) => {
      expect(billKeys(q)).toContainEqual({ wa: true, billType: "SB", baseNumber: 5001 });
    },
  );

  it("keeps other legislatures' types whole", () => {
    expect(billKeys("H.R. 25")).toContainEqual({ wa: false, billType: "HR", baseNumber: 25 });
    // ESSB is not a Washington label outside Washington, so it is not stripped there.
    expect(billKeys("ESSB 5001")).toContainEqual({ wa: false, billType: "ESSB", baseNumber: 5001 });
  });

  it("reads a bare number as any bill with that number", () => {
    expect(billKeys("1427")).toEqual([{ wa: null, billType: null, baseNumber: 1427 }]);
  });

  it("finds nothing in words", () => {
    expect(billKeys("housing")).toEqual([]);
    expect(billKeys("hb")).toEqual([]);
    expect(billKeys("hb 0")).toEqual([]);
    expect(billKeys("affordable housing 2025")).toEqual([]);
  });
});

describe("prefixTsQuery", () => {
  it("matches every word as a prefix", () => {
    expect(prefixTsQuery("affordable hous")).toBe("affordable:* & hous:*");
  });

  it("drops tsquery syntax so no input can break the query", () => {
    expect(prefixTsQuery("o'brien & | ! (school):*")).toBe("o:* & brien:* & school:*");
    expect(prefixTsQuery("&&& !!!")).toBeNull();
    expect(prefixTsQuery("")).toBeNull();
  });

  it("keeps at most eight words", () => {
    expect(prefixTsQuery("a b c d e f g h i j")!.split(" & ")).toHaveLength(8);
  });
});

describe("likePattern", () => {
  it("escapes LIKE wildcards", () => {
    expect(likePattern("50%_off\\")).toBe("%50\\%\\_off\\\\%");
  });
});

describe("highlight", () => {
  it("marks each query word, ignoring case", () => {
    expect(highlight("Concerning affordable housing", "hous afford")).toEqual([
      { text: "Concerning ", match: false },
      { text: "afford", match: true },
      { text: "able ", match: false },
      { text: "hous", match: true },
      { text: "ing", match: false },
    ]);
  });

  it("matches only at the start of a word", () => {
    expect(highlight("Lighthouse rules", "house")).toEqual([{ text: "Lighthouse rules", match: false }]);
  });

  it("marks a bill number typed without its space", () => {
    expect(highlight("HB 1427", "hb1427")).toEqual([{ text: "HB 1427", match: true }]);
  });

  it("returns the text whole when nothing matches", () => {
    expect(highlight("Ways and Means", "zzz")).toEqual([{ text: "Ways and Means", match: false }]);
    expect(highlight("Ways and Means", "")).toEqual([{ text: "Ways and Means", match: false }]);
  });
});

describe("resultHref", () => {
  const bill = { kind: "bills" as const, id: "b1", href: "/bills/wa/2025-2026/hb-1427" };
  it("keeps public pages on the public site and uses workspace pages inside one", () => {
    expect(resultHref(bill, null)).toBe(bill.href);
    expect(resultHref(bill, "/w/acme")).toBe("/w/acme/bills/b1");
    expect(resultHref({ kind: "votes", id: "v1", href: "/votes/v1" }, "/w/acme")).toBe("/w/acme/votes/v1");
    expect(resultHref({ kind: "legislators", id: "p1", href: "/people/p1" }, "/w/acme")).toBe("/people/p1");
  });
});

describe("the search route", () => {
  it("is public and listed with the public routes", () => {
    expect(PUBLIC_ROUTES).toContain("/api/search");
    expect(isPublic(GET)).toBe(true);
    expect(isPublicPath("/api/search")).toBe(true);
  });

  it("opens without a session and is rate-limited per IP", async () => {
    const limiter = memoryLimiter(() => 0);
    const req = { pathname: "/api/search", sessionUserId: null, ip: "198.51.100.34", wantsJson: true };
    for (let i = 0; i < LIMITS.public.limit; i++) expect(await gate(req, limiter)).toBeNull();
    expect((await gate(req, limiter))?.status).toBe(429);
  });

  it("answers a short query with no groups and no database read", async () => {
    const res = await GET(new Request("http://localhost/api/search?q=h"));
    expect(res.status).toBe(200);
    expect(await res.json()).toMatchObject({ q: "h", groups: [] });
  });
});

describe("search reads", () => {
  const t = tag();
  let sessionId = "";
  let billId = "";
  let otherJur = "";
  let personId = "";
  let committeeId = "";
  let voteId = "";
  let web: Client;
  // A number no real bill uses, so real data cannot interfere.
  const n = 80000 + (parseInt(t.slice(0, 4), 16) % 9999);
  const surname = `Quillfeather${t}`;

  beforeAll(async () => {
    web = await webClient();
    const c = await admin();
    try {
      // Washington comes from test/shared-fixtures-setup.ts; this file never creates or deletes it.
      const j = (await c.query<{ id: string }>("select id from core.jurisdictions where abbr = 'wa' and kind = 'state'")).rows[0]!.id;
      sessionId = (
        await c.query<{ id: string }>(
          `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
           values ($1, $2, $3, 'biennium', true, '2099-01-11') returning id`,
          [j, `test-${t}`, `Test session ${t}`],
        )
      ).rows[0]!.id;
      billId = (
        await c.query<{ id: string }>(
          `insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier, title, stage,
                                   last_action_on, content_hash, changed_at)
           values ($1, $2, 'SB', $3, $4, $5, 'in_committee', '2099-01-12', '\\x00', now()) returning id`,
          [j, sessionId, n, `SB ${n}`, `Concerning zephyrine${t} schools`],
        )
      ).rows[0]!.id;
      // Another legislature with the same number and type: a Washington label must not reach it.
      otherJur = `ocd-jurisdiction/test:k34-${t}/government`;
      await c.query(
        `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
         values ($1, 'city', $2, $3, 'America/Chicago', 'Test Council')`,
        [otherJur, `Test ${t}`, `q${t}`],
      );
      const otherSession = (
        await c.query<{ id: string }>(
          // K-1037: not begun, like the Washington session above. With no start date it would count
          // as current and rank ahead of a session not begun (decision 0907).
          `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
           values ($1, '2099', '2099', 'regular', true, '2099-01-11') returning id`,
          [otherJur],
        )
      ).rows[0]!.id;
      await c.query(
        `insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier, title, stage,
                                 content_hash, changed_at)
         values ($1, $2, 'ESSB', $3, $4, 'Other council bill', 'introduced', '\\x00', now())`,
        [otherJur, otherSession, n, `ESSB ${n}`],
      );
      personId = (
        await c.query<{ id: string }>(
          "insert into core.people (full_name, sort_name) values ($1, $1) returning id",
          [`Ada ${surname}`],
        )
      ).rows[0]!.id;
      await c.query(
        `insert into core.person_roles (person_id, chamber_id, party, start_date) values ($1, 'wa-upper', 'Democratic', '2099-01-11')`,
        [personId],
      );
      committeeId = (
        await c.query<{ id: string }>(
          `insert into core.committees (jurisdiction_id, chamber_id, name, kind) values ($1, 'wa-upper', $2, 'policy') returning id`,
          [j, `Early Learning ${t}`],
        )
      ).rows[0]!.id;
      voteId = (
        await c.query<{ id: string }>(
          `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold, record_kind,
                                   result, source_key)
           values ($1, 'wa-upper', $2, '2099-02-01', 'Third reading, final passage', 'passage', 'majority_elected',
                   'roll_call', 'pass', $3) returning id`,
          [sessionId, billId, `test-${t}`],
        )
      ).rows[0]!.id;
      await c.query(
        `insert into core.vote_casts (vote_id, person_id, name_raw, position) values ($1, $2, $3, 'aye')`,
        [voteId, personId, surname],
      );
    } finally {
      await c.end();
    }
  });

  afterAll(async () => {
    const c = await admin();
    try {
      await c.query("delete from core.votes where id = $1", [voteId]);
      await c.query("delete from core.committees where id = $1", [committeeId]);
      await c.query("delete from core.person_roles where person_id = $1", [personId]);
      await c.query("delete from core.people where id = $1", [personId]);
      await c.query("delete from core.bills where session_id = $1 or jurisdiction_id = $2", [sessionId, otherJur]);
      await c.query("delete from core.sessions where id = $1 or jurisdiction_id = $2", [sessionId, otherJur]);
      await c.query("delete from core.jurisdictions where id = $1", [otherJur]);
    } finally {
      await c.end();
    }
    await web?.end();
  });

  const group = (r: Awaited<ReturnType<typeof searchAll>>, kind: string) => r.find((g) => g.kind === kind)?.items ?? [];

  it("finds dashboard and code names, citations and headings", async () => {
    for (const [name, abbr] of Object.entries({ WA: "wa", Washington: "wa", Congress: "us", California: "ca", "Puerto Rico": "pr" })) {
      expect(group(await searchAll(web, name), "dashboards")[0]?.href).toBe(`/dashboards/${abbr}`);
    }
    expect(group(await searchAll(web, "RCW"), "statutes")[0]?.href).toBe("/law/wa");
    const c = await admin();
    try {
      await c.query("begin");
      await c.query(`insert into core.statute_nodes(jurisdiction_id,cite,level,heading,source_url,official_url,sort_key)
        select id,$1,'section',$2,'url','url','1' from core.jurisdictions where abbr='wa'`, [`RCW 9.41.${n}`, surname]);
      for (const q of [`RCW 9.41.${n}`, `9.41.${n}`, surname]) {
        expect(group(await searchAll(c, q), "statutes").some(i => i.number === `RCW 9.41.${n}`)).toBe(true);
      }
    } finally {
      await c.query("rollback");
      await c.end();
    }
  });

  it.each(["ESSB", "SB", "sb", "E2SSB"])("puts the bill first for %s and its number", async (prefix) => {
    for (const q of [`${prefix} ${n}`, `${prefix}${n}`]) {
      const bills = group(await searchAll(web, q), "bills");
      expect(bills[0]?.id, q).toBe(billId);
      expect(bills[0]).toMatchObject({ number: `SB ${n}`, exact: true });
      expect(bills[0]?.href).toMatch(new RegExp(`/bills/wa/test-${t}/sb-${n}$`));
    }
  });

  it("matches the other legislature's ESSB only by its own type", async () => {
    const bills = group(await searchAll(web, `ESSB ${n}`), "bills");
    expect(bills.map((b) => b.number)).toEqual(expect.arrayContaining([`SB ${n}`, `ESSB ${n}`]));
    const sbOnly = group(await searchAll(web, `SB ${n}`), "bills");
    expect(sbOnly.filter((b) => b.exact).map((b) => b.number)).toEqual([`SB ${n}`]);
  });

  it("finds a bill by the start of a title word", async () => {
    const bills = group(await searchAll(web, `zephyrine${t.slice(0, 2)}`), "bills");
    expect(bills.map((b) => b.id)).toContain(billId);
    expect(bills.find((b) => b.id === billId)?.context).toContain("In committee");
  });

  it("lists the votes on a matched bill", async () => {
    const votes = group(await searchAll(web, `SB ${n}`), "votes");
    expect(votes[0]).toMatchObject({ id: voteId, href: `/votes/${voteId}` });
    expect(votes[0]?.title).toContain("Third reading");
    expect(votes[0]?.context).toContain("Passed");
  });

  it("finds legislators and committees by part of a name", async () => {
    const people = group(await searchAll(web, `ada quillfeather${t.slice(0, 6)}`), "legislators");
    expect(people[0]).toMatchObject({ id: personId, href: `/people/${personId}`, suffix: "D" });
    const typo = group(await searchAll(web, `Ada Quilfeather${t}`), "legislators");
    expect(typo.map((p) => p.id)).toContain(personId);
    const committees = group(await searchAll(web, `early learning ${t}`), "committees");
    expect(committees[0]).toMatchObject({ id: committeeId, href: `/committees/${committeeId}` });
  });

  it("finds executive orders by number or by words in the title (decision 0598)", async () => {
    const c = await admin();
    const number = `99-${n}`;
    try {
      await c.query(
        `insert into core.executive_orders (jurisdiction_id, number, title, signed_on, status, source_url, content_hash, changed_at)
         select id, $1, $2, '2099-03-01', 'in_effect', 'https://example.test/eo.pdf', '\\x00', now()
           from core.jurisdictions where abbr = 'wa' and kind = 'state'`,
        [number, `Protecting zephyrine${t} waterways`],
      );
      const byWords = group(await searchAll(web, `zephyrine${t} waterways`), "orders");
      expect(byWords[0]).toMatchObject({
        kind: "orders",
        number,
        href: `/executive-orders/wa/${number}`,
        title: `Protecting zephyrine${t} waterways`,
        context: "Washington, signed Mar 1, 2099, In effect",
      });
      expect(group(await searchAll(web, `EO ${number}`), "orders").map((o) => o.number)).toEqual([number]);
      // A bill number names a bill, not an order.
      expect(group(await searchAll(web, `SB ${n}`), "orders")).toEqual([]);
    } finally {
      await c.query("delete from core.executive_orders where number = $1", [number]);
      await c.end();
    }
  });

  it("never returns an empty group, and has no PAC group without PAC pages", async () => {
    const result = await searchAll(web, `nothing-matches-${t}-xyz`);
    expect(result.every((g) => g.items.length > 0)).toBe(true);
    expect((await searchAll(web, surname)).some((g) => g.kind === ("pacs" as string))).toBe(false);
  });
});
