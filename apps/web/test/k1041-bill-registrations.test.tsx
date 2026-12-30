// K-1041 (decision 0911): a federal registration that names a bill shows in the bill's Lobbying
// section, so a "New lobbying registration" alert leads to its evidence before any rollup runs. It
// is a list of its own: never a reported organization, never in the count or the money.
import type { Client } from "pg";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

// The data cache, as one map: an entry is written on a miss and then served as it is.
const kept = vi.hoisted(() => new Map<string, string>());
vi.mock("next/cache", () => ({
  unstable_cache: (fill: () => Promise<string>, [key]: string[]) => async () => {
    if (!kept.has(key!)) kept.set(key!, await fill());
    return kept.get(key!)!;
  },
}));

import { GET } from "@/app/(public)/lobbying/bills/[id]/route";
import { nameCase } from "@/lib/nameCase";
import { BillRegistrations } from "@/components/lobbying/BillLobbying";
import { BILL_REGISTRATIONS, readBillLobbying, type BillLobbying } from "@/lib/data/lobbyingPublic";
import { admin, tag, webClient } from "./fixtures";
import { US_ID } from "./shared-fixtures-setup";

const t = tag();
const NAME = `K1041 ${t}`;
let root: Client;
let web: Client;
let session = "";
const bills: string[] = [];

const org = async (name: string, mergedInto: string | null = null) =>
  (
    await root.query<{ id: string }>(
      "insert into core.orgs (name, normalized_name, merged_into) values ($1, lower($1), $2) returning id",
      [`${NAME} ${name}`, mergedInto],
    )
  ).rows[0]!.id;
const filing = (n: string, posted: string) => ({ filing_uuid: n, registrant: `Firm ${n}`, url: `https://lda.gov/filings/public/filing/${n}/print/`, posted });
const link = (orgId: string, billId: string, via: string, filings: object[]) =>
  root.query("insert into core.lobby_bill_links (org_id, bill_id, period_start, via, evidence) values ($1, $2, '2026-10-01', $3, $4::jsonb)", [
    orgId,
    billId,
    via,
    JSON.stringify({ source: "lda", filings }),
  ]);

beforeAll(async () => {
  root = await admin();
  web = await webClient();
  session = (
    await root.query<{ id: string }>(
      "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering) values ($1, $2, $2, 'congress', true) returning id",
      [US_ID, `k1041-${t}`],
    )
  ).rows[0]!.id;
  for (const n of [1, 2, 3]) {
    bills.push(
      (
        await root.query<{ id: string }>(
          `insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier, title, stage, content_hash, changed_at)
           values ($1, $2, 'HR', $3, 'HR ' || $3::int, 'A bill', 'in_committee', '\\x01', now()) returning id`,
          [US_ID, session, 9040 + n],
        )
      ).rows[0]!.id,
    );
  }
  const kept = await org("Coalition");
  const merged = await org("Coalition Inc", kept);
  const other = await org("Alliance");
  await link(kept, bills[0]!, "registration", [filing("a", "2026-12-01")]);
  await link(merged, bills[0]!, "registration", [filing("b", "2026-12-20")]);
  await link(other, bills[0]!, "registration", [{ ...filing("c", "2026-12-10"), registrant: "CAPITOL COUNSEL LLC" }]);
  await link(other, bills[0]!, "report", [filing("d", "2026-12-11")]); // a report's link is no registration
  await root.query(
    `with o as (insert into core.orgs (name, normalized_name) select $1 || ' many ' || g, lower($1 || ' many ' || g) from generate_series(1, 30) g returning id)
     insert into core.lobby_bill_links (org_id, bill_id, period_start, via, evidence)
     select id, $2, '2026-10-01', 'registration', $3::jsonb from o`,
    [NAME, bills[1], JSON.stringify({ source: "lda", filings: [filing("e", "2026-12-02")] })],
  );
}, 60_000);

afterAll(async () => {
  if (root) {
    await root.query("delete from core.lobby_bill_links where bill_id = any($1::uuid[])", [bills]);
    await root.query("delete from core.bills where id = any($1::uuid[])", [bills]);
    if (session) await root.query("delete from core.sessions where id = $1", [session]);
    await root.query("delete from core.orgs where name like $1 || ' %' and merged_into is not null", [NAME]);
    await root.query("delete from core.orgs where name like $1 || ' %'", [NAME]);
    await root.end();
  }
  if (web) await web.end();
});

describe("the registrations that name a bill", () => {
  it("are read newest first, a merged organization once, and apart from the reports", async () => {
    const got = (await readBillLobbying(web, bills[0]!))!;
    expect(got.registrationTotal).toBe(2);
    expect(got.registrations!.map((r) => [r.name, r.posted, r.filings.map((f) => f.url.split("/").at(-3)), r.page])).toEqual([
      [`${NAME} Coalition`, "2026-12-20", ["b", "a"], false],
      [`${NAME} Alliance`, "2026-12-10", ["c"], false],
    ]);
    // Neither the count nor the rows of the reports, which alone carry periods and money.
    expect(got).toMatchObject({ total: 0, orgs: [] });
  });

  it("are capped, with the full count said, and absent where there are none", async () => {
    const many = (await readBillLobbying(web, bills[1]!))!;
    expect(many.registrationTotal).toBe(30);
    expect(many.registrations).toHaveLength(BILL_REGISTRATIONS);
    const html = renderToStaticMarkup(<BillRegistrations rows={many.registrations!} total={many.registrationTotal!} />);
    expect(html).toContain("30 organizations named this bill when registering to lobby.");
    expect(html).toContain("The newest 25 are listed.");
    const none = (await readBillLobbying(web, bills[2]!))! as BillLobbying;
    expect(none).toMatchObject({ registrations: [], registrationTotal: 0 });
  });

  it("reach the page in normal case, as the reports' names do (K-1049)", async () => {
    const res = await GET(new Request(`http://k.test/lobbying/bills/${bills[0]}`), { params: Promise.resolve({ id: bills[0]! }) });
    const body = (await res.json()) as BillLobbying;
    expect(body.registrations![1]!.filings[0]!.filer).toBe(nameCase("CAPITOL COUNSEL LLC"));
    expect(body.registrations![1]!.filings[0]!.filer).not.toBe("CAPITOL COUNSEL LLC");
  });

  it("are read now for a reader who came from an alert, and no cache keeps that read", async () => {
    const get = async (query: string) => {
      const res = await GET(new Request(`http://k.test/lobbying/bills/${bills[2]}${query}`), { params: Promise.resolve({ id: bills[2]! }) });
      return { total: ((await res.json()) as BillLobbying).registrationTotal, control: res.headers.get("cache-control") };
    };
    expect((await get("")).total).toBe(0);
    const entries = kept.size;
    await link(await org("Newcomer"), bills[2]!, "registration", [filing("f", "2026-12-24")]);
    expect((await get("")).total).toBe(0); // the shared entry, minutes old
    expect(await get("?event=7")).toEqual({ total: 1, control: "no-store" });
    expect(kept.size).toBe(entries);
  });

  it("show the organization, the day posted and a link to each filing, and no money", async () => {
    const got = (await readBillLobbying(web, bills[0]!))!;
    const html = renderToStaticMarkup(<BillRegistrations rows={got.registrations!} total={2} />);
    expect(html).toContain('id="lobbying-registrations"');
    expect(html).toContain(`${NAME} Coalition`);
    expect(html).toContain("Dec 20, 2026");
    expect(html).toContain('href="https://lda.gov/filings/public/filing/b/print/"');
    expect(html).toContain("A registration reports no spending.");
    expect(html).not.toContain("$");
    expect(html).not.toMatch(/>Support|>Oppose/);
  });
});
