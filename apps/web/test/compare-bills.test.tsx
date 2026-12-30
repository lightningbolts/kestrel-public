// K-58: comparing bills across legislatures and where a policy spread (decision 0069). Three test
// legislatures each get a bill; core rows are written as the superuser, standing in for the
// normalizer and the text worker. Reads go through the web role, and the comparison request runs
// as a signed-in user through asUser.
import { renderToStaticMarkup } from "react-dom/server";
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { asUser } from "@/lib/db";
import {
  CompareRefused,
  compareDefaults,
  compareHref,
  matchSections,
  parseBillIds,
  policySpread,
  requestComparison,
  setKey,
  spreadSentence,
  synthesisBody,
} from "@/lib/data/compare";
import { withPublic } from "@/lib/data/public";
import { formatDate } from "@/lib/format";
import { admin, cleanup, makeCore, makeUser, tag, type Core } from "./fixtures";

const session = vi.hoisted(() => ({ userId: null as string | null }));
vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => session.userId }));
vi.mock("@/lib/data/reps", async (orig) => ({ ...(await orig<object>()), readDistrictCookie: async () => null }));
vi.mock("@/lib/data/pageLoads", async (orig) => {
  const real = await orig<typeof import("@/lib/data/pageLoads")>();
  const { publicBill, withPublic: read } = await import("@/lib/data/public");
  return {
    ...real,
    loadBill: async (_state: string, _session: string, id: string) => {
      const page = await read((client) => publicBill(client, id));
      return page ? { ...page, currentSessionIdentifier: null } : null;
    },
  };
});

const tags = [tag(), tag(), tag()];
const cores: Core[] = [];
let c: Client;
let user: { id: string };
const v: string[] = [];
const bill = (i: number) => cores[i]!.bills[0]!.id;

const detail = (overview: string, sections: { section: string; cite?: string; change: string }[]) =>
  JSON.stringify({ overview, changes: ["Longer notice."], affected: ["Landlords"], money: [], dates: [], sections });

beforeAll(async () => {
  for (const t of tags) cores.push(await makeCore(t));
  c = await admin();
  user = await makeUser(tags[0]!, "Comparer");
  // B started first, then A (the fixture's Jan 12, 2027), then C.
  await c.query("update core.bills set introduced_on = '2026-03-01' where id = $1", [bill(1)]);
  await c.query("update core.bills set introduced_on = '2027-02-10' where id = $1", [bill(2)]);
  // A and B's newest action (Feb 22) is on or before their last-action date, as the normalizer
  // stores it; C keeps the fixture's Feb 20.
  await c.query("update core.bills set last_action_on = '2027-02-22' where id = any($1)", [[bill(0), bill(1)]]);
  // C's newest action was withdrawn by the source: it is kept with removed_at set and never shown.
  await c.query("update core.bill_actions set removed_at = now() where bill_id = $1 and ordinal = 4", [bill(2)]);
  for (const i of [0, 1, 2]) {
    const r = await c.query<{ id: string }>(
      `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url, text_sha256, text_object_key)
       values ($1, $2, 'Introduced', 30, $3, '\\x00', $4) returning id`,
      [bill(i), `k58-${tags[i]}`, `https://example.test/k58-${i}.pdf`, `text/k58-${tags[i]}.txt`],
    );
    v.push(r.rows[0]!.id);
  }
  await c.query(
    `insert into core.detailed_summaries (version_id, prompt_version, model, body, input_chars, text_chars) values
       ($1, 'k54-v1', 'fake-model', $3, 10, 10), ($2, 'k54-v1', 'fake-model', $4, 10, 10)`,
    [
      v[0],
      v[1],
      detail("A raises rent notice to 90 days.", [
        { section: "Sec. 1", cite: "RCW 59.18.140", change: "Landlords must give tenants ninety days written notice of rent increases." },
        { section: "Sec. 2", change: "Creates a relocation assistance fund for displaced tenants." },
      ]),
      detail("B raises rent notice to 60 days.", [
        { section: "Section 4", change: "Landlords must give tenants sixty days written notice of rent increases." },
        { section: "Section 5", change: "Requires annual reports from the housing agency." },
      ]),
    ],
  );
  await c.query(
    `insert into core.summaries (version_id, style, prompt_version, model, body) values ($1, 'plain', 'k12-v1', 'fake-model', $2)`,
    [v[2], "C caps rent increases at notice."],
  );
  await c.query(
    `insert into core.related_bills (bill_id, related_bill_id, same_jurisdiction, rank, similarity, version_id, related_version_id, method)
     values ($1, $2, false, 1, 0.6, $4, $5, 'k54-minhash-v1'), ($1, $3, false, 2, 0.4, $4, $6, 'k54-minhash-v1'),
            ($1, $7, true, 1, 0.9, $4, $4, 'k54-minhash-v1')`,
    [bill(0), bill(1), bill(2), v[0], v[1], v[2], cores[0]!.bills[1]!.id],
  );
});

afterAll(async () => {
  await c.query("delete from ingest.jobs where kind = 'compare_bills' and payload ->> 'requested_by' = $1", [user.id]);
  await c.query("delete from core.bill_comparisons where bill_ids && $1::uuid[]", [[bill(0), bill(1), bill(2)]]);
  await c.end();
  for (const t of tags) await cleanup(t);
});

describe("policy spread", () => {
  it("lists the bill and its matches in other legislatures in date order", async () => {
    const spread = await withPublic((client) => policySpread(client, bill(0)));
    expect(spread.map((s) => [s.billId, s.self, s.startedOn])).toEqual([
      [bill(1), false, "2026-03-01"],
      [bill(0), true, "2027-01-12"],
      [bill(2), false, "2027-02-10"],
    ]);
    // The match in the bill's own legislature is not part of the spread.
    expect(spread.some((s) => s.billId === cores[0]!.bills[1]!.id)).toBe(false);
    expect(spreadSentence(spread, formatDate)).toBe(
      `First introduced in Test ${tags[1]} on Mar 1, 2026, then Test ${tags[0]}, then Test ${tags[2]}.`,
    );
    expect(compareDefaults(bill(0), spread)).toEqual([bill(0), bill(1), bill(2)]);
    // A bill with no matches elsewhere has no spread.
    expect(await withPublic((client) => policySpread(client, bill(2)))).toEqual([]);
  });

  it("shows on the bill page with a link for every bill and the way to compare", async () => {
    const { default: BillPage } = await import("@/app/(public)/bills/[state]/[session]/[id]/page");
    const html = renderToStaticMarkup(
      await BillPage({ params: Promise.resolve({ state: "x", session: "x", id: bill(0) }), searchParams: Promise.resolve({}) }),
    );
    expect(html).toContain("<h2>Where this policy spread</h2>");
    expect(html).toContain(`First introduced in Test ${tags[1]} on Mar 1, 2026`);
    expect(html).toContain(`<a class="bill-no" href="/bills/t${tags[1]}/2027-2028/hb-1">T${tags[1]!.toUpperCase()} HB 1</a>`);
    expect(html).toContain(`<a class="bill-no" href="/bills/t${tags[2]}/2027-2028/hb-1">T${tags[2]!.toUpperCase()} HB 1</a>`);
    expect(html).toContain("<strong>Machine-matched.</strong> Bills in other legislatures");
    expect(html).toContain(`href="${compareHref([bill(0), bill(1), bill(2)])}"`);
    expect(html).toContain("Compare with similar bills");
  });
});

describe("matching", () => {
  it("parses the address into at most six distinct ids", () => {
    const a = bill(0).toUpperCase();
    expect(parseBillIds(`${a},${bill(0)}, nope ,${bill(1)}`)).toEqual([bill(0), bill(1)]);
    expect(parseBillIds(undefined)).toEqual([]);
    const many = Array.from({ length: 8 }, (_, i) => `00000000-0000-7000-8000-00000000000${i}`);
    expect(parseBillIds(many.join(","))).toHaveLength(6);
    expect(setKey(["b", "A", "c"])).toBe("a,b,c");
  });

  it("lines up sections that share their key words and leaves the rest on rows of their own", () => {
    const rows = matchSections([
      {
        id: "a",
        sections: [
          { section: "Sec. 1", cite: null, change: "Landlords must give tenants ninety days written notice of rent increases." },
          { section: "Sec. 2", cite: null, change: "Creates a relocation assistance fund." },
        ],
      },
      {
        id: "b",
        sections: [
          { section: "Section 5", cite: null, change: "Requires annual reports from the housing agency." },
          { section: "Section 4", cite: null, change: "Landlords must give tenants sixty days written notice of rent increases." },
        ],
      },
      { id: "c", sections: [] },
    ]);
    expect(rows).toHaveLength(3);
    expect(Object.keys(rows[0]!.cells).sort()).toEqual(["a", "b"]);
    expect(rows[0]!.cells.b![0]!.section).toBe("Section 4");
    expect(rows[0]!.shared).toEqual(["days", "give", "increase"]);
    expect(rows.slice(1).map((r) => Object.keys(r.cells))).toEqual([["a"], ["b"]]);
    expect(rows[1]!.shared).toEqual([]);
  });

  it("reads a stored synthesis defensively", () => {
    expect(synthesisBody({ common: [] }, ["a"])).toBeNull();
    expect(
      synthesisBody(
        {
          overview: "Differ.",
          common: ["Both", 4],
          differences: [
            { topic: "Notice", bills: [{ bill_id: "a", approach: "90" }, { bill_id: "b", approach: "60" }, { bill_id: "z", approach: "?" }] },
            { topic: "Fund", bills: [{ bill_id: "a", approach: "Yes" }] },
          ],
        },
        ["a", "b"],
      ),
    ).toEqual({
      overview: "Differ.",
      common: ["Both"],
      differences: [{ topic: "Notice", bills: [{ billId: "a", approach: "90" }, { billId: "b", approach: "60" }] }],
    });
  });
});

describe("the comparison page", () => {
  const page = async (query: Record<string, string>) => {
    const { default: ComparePage } = await import("@/app/(public)/compare/page");
    return renderToStaticMarkup(await ComparePage({ searchParams: Promise.resolve(query) }));
  };

  it("shows the bills side by side, each linked, with summaries and matched sections", async () => {
    session.userId = null;
    const html = await page({ bills: [bill(0), bill(1), bill(2)].join(",") });
    for (const i of [0, 1, 2]) {
      expect(html).toContain(`<a class="bill-no" href="/bills/t${tags[i]}/2027-2028/hb-1">T${tags[i]!.toUpperCase()} HB 1</a>`);
    }
    expect(html).toContain("<h2>At a glance</h2>");
    expect(html).toContain("Jan 12, 2027"); // introduced
    // The last action's date and description come from one live row; C's withdrawn one is skipped.
    expect(html).toContain('Feb 22, 2027<span class="block note">First reading, referred to Housing.</span>');
    expect(html).toContain('Feb 20, 2027<span class="block note">Third reading, passed; yeas, 57; nays, 40.</span>');
    expect(html).toContain("A raises rent notice to 90 days.");
    expect(html).toContain("C caps rent increases at notice.");
    expect(html).toContain("No detailed summary yet");
    expect(html).toContain("<h2>What each bill does, section by section</h2>");
    expect(html).toContain("<td>days, give, increase</td>");
    // No synthesis yet, and a signed-out reader is asked to sign in, not offered the button.
    expect(html).toContain("No comparison of these bills has been written yet.");
    expect(html).toContain("to request an AI-generated");
    expect(html).not.toContain("Write a comparison");
    expect(html).not.toMatch(/mock/i);
  });

  it("offers a signed-in reader the request and says when one is waiting", async () => {
    session.userId = user.id;
    const ids = [bill(0), bill(1)];
    let html = await page({ bills: ids.join(",") });
    expect(html).toContain(">Write a comparison</button>");
    expect(html).toContain(`name="bills" value="${ids.join(",")}"`);
    await asUser(user.id, (_db, client) => requestComparison({ client }, user.id, ids));
    html = await page({ bills: ids.join(","), asked: "queued" });
    expect(html).toContain("Your comparison is being written and is usually ready within a few minutes.");
    // The request's own notice says it is on its way, so the pending line does not repeat it.
    expect(html).not.toContain("One is being written now.");
    expect(html).not.toContain(">Write a comparison</button>");
    // A later visit without the notice still says one is waiting.
    html = await page({ bills: ids.join(",") });
    expect(html).toContain("One is being written now.");
    expect(html).not.toContain(">Write a comparison</button>");
    session.userId = null;
  });

  it("shows a stored synthesis labeled as AI-generated with its model and date", async () => {
    const ids = [bill(0), bill(2)];
    const cAt = (
      await c.query<{ at: string }>(`select to_json(created_at) #>> '{}' as at from core.summaries where version_id = $1`, [v[2]])
    ).rows[0]!.at;
    await c.query(
      `insert into core.bill_comparisons (set_key, bill_ids, inputs, inputs_key, prompt_version, model, body, created_at)
       values ($1, $2, $3, 'k', 'k58-v1', 'gemini-test', $4, '2027-03-01T20:00:00Z')`,
      [
        setKey(ids),
        ids,
        JSON.stringify([
          { bill_id: bill(0), label: "A", source: "plain", version_id: bill(0) },
          { bill_id: bill(2), label: "C", source: "plain", version_id: v[2], summary_at: cAt },
        ]),
        JSON.stringify({
          overview: "A sets a notice period; C caps increases.",
          common: ["Both regulate rent increases."],
          differences: [{ topic: "Notice period", bills: [{ bill_id: bill(0), approach: "90 days." }, { bill_id: bill(2), approach: "None." }] }],
        }),
      ],
    );
    const html = await page({ bills: ids.join(",") });
    expect(html).toContain("<strong>AI-generated.</strong> Written by a language model (gemini-test) on Mar 1, 2027");
    expect(html).toContain("A sets a notice period; C caps increases.");
    expect(html).toContain("<td>Notice period</td><td>90 days.</td><td>None.</td>");
    expect(html).toMatch(/As of .*, from Kestrel&#x27;s comparison job, from the stored bill summaries\./);
    // A now has a detailed summary the synthesis did not read.
    expect(html).toContain(`Out of date: newer summaries are available for T${tags[0]!.toUpperCase()} HB 1.</p>`);
    // Bills to add come from legislatures not already in the comparison.
    expect(html).toContain(`Add T${tags[1]!.toUpperCase()} HB 1</a>`);
    expect(html).not.toContain(`Add T${tags[0]!.toUpperCase()} HB 2</a>`);
  });

  it("shows the synthesis written from the summaries each bill shows now, and flags a newer plain summary", async () => {
    session.userId = user.id;
    const ids = [bill(1), bill(2)];
    const at = async (table: string, version: string) =>
      (
        await c.query<{ at: string }>(
          `select to_json(created_at) #>> '{}' as at from ${table} where version_id = $1 order by created_at desc limit 1`,
          [version],
        )
      ).rows[0]!.at;
    const inputs = async (plainAt: string) =>
      JSON.stringify([
        { bill_id: bill(1), label: "B", source: "detail", version_id: v[1], summary_at: await at("core.detailed_summaries", v[1]!) },
        { bill_id: bill(2), label: "C", source: "plain", version_id: v[2], summary_at: plainAt },
      ]);
    const store = async (overview: string, plainAt: string, createdAt: string) =>
      c.query(
        `insert into core.bill_comparisons (set_key, bill_ids, inputs, inputs_key, prompt_version, model, body, created_at)
         values ($1, $2, $3, $4, 'k58-v1', 'gemini-test', $5, $6)`,
        [setKey(ids), ids, await inputs(plainAt), overview, JSON.stringify({ overview, common: [], differences: [] }), createdAt],
      );
    const first = await at("core.summaries", v[2]!);
    await store("Written from the first summaries.", first, "2027-03-01T20:00:00Z");
    let html = await page({ bills: ids.join(",") });
    expect(html).toContain("Written from the first summaries.");
    expect(html).not.toContain("Out of date: newer summaries");

    // C, which has no detailed summary, gets a newer plain summary: the synthesis is flagged.
    await c.query(
      `insert into core.summaries (version_id, style, prompt_version, model, body) values ($1, 'plain', 'k12-v9', 'fake-model', $2)`,
      [v[2], "C now caps rent increases at 5 percent."],
    );
    html = await page({ bills: ids.join(",") });
    expect(html).toContain(`Out of date: newer summaries are available for T${tags[2]!.toUpperCase()} HB 1.</p>`);
    expect(html).toContain(">Update comparison</button>");

    // The row written from the newer summary is shown, current.
    await store("Written from the newer summary.", await at("core.summaries", v[2]!), "2027-03-05T20:00:00Z");
    html = await page({ bills: ids.join(",") });
    expect(html).toContain("Written from the newer summary.");
    expect(html).not.toContain("Out of date: newer summaries");

    // The newer summary goes away (its version withdrawn, say): the row written from what the bill
    // shows now wins over the newest row.
    await c.query("delete from core.summaries where version_id = $1 and prompt_version = 'k12-v9'", [v[2]]);
    html = await page({ bills: ids.join(",") });
    expect(html).toContain("Written from the first summaries.");
    expect(html).not.toContain("Out of date: newer summaries");
    session.userId = null;
  });

  it("asks for a second bill when only one is given", async () => {
    const html = await page({ bills: bill(0) });
    expect(html).toContain("Search for 2 to 6 bills to compare side by side.");
  });
});

describe("asking for a comparison", () => {
  it("queues one job per set, holds each reader to the daily limit, and needs summaries", async () => {
    const run = (ids: string[], limit?: number) =>
      asUser(user.id, (_db, client) => requestComparison({ client }, user.id, ids, limit));
    // The set from the page test is already waiting: not queued again.
    expect(await run([bill(1), bill(0)])).toBe(false);
    expect(await run([bill(1), bill(2)])).toBe(true);
    const { rows } = await c.query(
      `select payload, priority from ingest.jobs where kind = 'compare_bills' and payload ->> 'requested_by' = $1 order by id`,
      [user.id],
    );
    expect(rows).toHaveLength(2);
    expect(rows[1].payload.bill_ids).toEqual(setKey([bill(1), bill(2)]).split(","));
    await expect(run([bill(0), bill(1), bill(2)], 2)).rejects.toMatchObject({ code: "limit" });
    await expect(run([bill(0)])).rejects.toBeInstanceOf(CompareRefused);
    // A bill with no stored summary cannot be compared yet.
    await expect(run([bill(0), cores[1]!.bills[1]!.id])).rejects.toMatchObject({ code: "summary" });
  });
});
