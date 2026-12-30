// K-317 (decision 0390): list pages keep still while a filter loads, and /bills loads faster.
// The list tables have fixed column widths, so a new page of rows never moves a column; the list
// panel keeps the old rows, dimmed, while the next list loads; a total counts live only the
// legislatures the dashboards job has not counted yet; and the chamber filter reads its index.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { Client, ClientBase, QueryConfig } from "pg";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => {} }), useSearchParams: () => null }));
// Every panel renders as it does while the next list loads.
vi.mock("react", async (importOriginal) => ({
  ...(await importOriginal<typeof import("react")>()),
  useTransition: () => [true, (f: () => void) => f()],
}));

import { BillFilterPanel, type BillFilterMenus } from "@/components/BillFilters";
import { OrderFilterPanel } from "@/components/OrderFilters";
import { PeopleFilterPanel } from "@/components/PeopleFilters";
import { parseBillFilters } from "@/lib/bill-filters";
import { billTypesWithBills } from "@/lib/data/bill-filters";
import { countBills } from "@/lib/data/public";
import { admin, tag, webClient } from "./fixtures";
import { siteCss } from "./k377-css";

const root = join(__dirname, "..");
const css = siteCss().replace(/\/\*[\s\S]*?\*\//g, "");
/** The declarations of `selector`, at the top level or inside the media query `media`. */
function rule(selector: string, media?: string): string {
  let text = css;
  if (media) {
    // Every block of that media query; each ends at the first line that is a lone closing brace.
    const head = `@media ${media} {`;
    const blocks: string[] = [];
    for (let at = css.indexOf(head); at > -1; at = css.indexOf(head, at + 1)) blocks.push(css.slice(at, css.indexOf("\n}", at)));
    text = blocks.join("\n");
  }
  const esc = selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return [...text.matchAll(new RegExp(`(?:^|\\n)\\s*${esc} \\{([^}]*)\\}`, "g"))].map((m) => m[1]!).join(";");
}
const source = (path: string) => readFileSync(join(root, path), "utf8");

const rows = (
  <table className="t bill-list">
    <tbody>
      <tr>
        <td className="col-bill">HB 1427</td>
        <td className="col-title">Old row title</td>
      </tr>
    </tbody>
  </table>
);

describe("the list keeps its columns", () => {
  it("gives the list tables a fixed layout", () => {
    expect(rule(".list-panel table.t")).toMatch(/table-layout:\s*fixed/);
  });

  it("sets widths for the bill number, stage, and tracking columns, and leaves title and last action the rest", () => {
    for (const col of ["col-bill", "col-stage", "col-track"]) {
      expect(rule(`.t.bill-list .${col}`), col).toMatch(/width:\s*[\d.]+rem/);
    }
    for (const col of ["col-title", "col-action"]) expect(rule(`.t.bill-list .${col}`), col).not.toMatch(/(^|;)\s*width:/);
    // The bills page's header row carries the classes, since a fixed layout reads its widths there.
    const page = source("app/(public)/bills/(index)/page.tsx");
    expect(page).toContain('className="t bill-list"');
    for (const col of ["col-bill", "col-title", "col-stage", "col-action", "col-track"]) {
      expect(page).toContain(`<th className="${col}">`);
    }
  });

  it("sets widths for the people and executive order columns", () => {
    const people = source("app/(public)/people/(index)/page.tsx");
    expect(people).toContain('className="t stack people-list"');
    for (const col of ["col-member", "col-district", "col-where", "col-tenure", "col-bills"]) {
      expect(people).toContain(`<th className="${col}">`);
      expect(rule(`.t.people-list .${col}`), col).toMatch(/width:\s*[\d.]+rem/);
    }
    const orders = source("app/(public)/executive-orders/page.tsx");
    expect(orders).toContain('className="t stack order-list"');
    for (const col of ["col-order", "col-issuer", "col-signed", "col-status"]) {
      expect(orders).toContain(`<th className="${col}">`);
      expect(rule(`.t.order-list .${col}`), col).toMatch(/width:\s*[\d.]+rem/);
    }
  });

  it("reserves the summary line's height and share of the line", () => {
    const summary = rule(".list-summary");
    expect(summary).toMatch(/min-height:\s*2lh/);
    expect(summary).toMatch(/flex:\s*1 1 20rem/);
  });

  it("stacks each bill inside a 375 px screen", () => {
    // Up to 820 px since K-330, so a 641 to 820 px screen stacks too (decision 0402).
    const phone = "(max-width: 820px)";
    expect(rule(".t.bill-list tr", phone)).toMatch(/grid-template-columns:\s*minmax\(0, 1fr\) auto/);
    expect(rule(".t.bill-list tr", phone)).toMatch(/padding:\s*12px 16px/);
    expect(rule(".t.bill-list .stage", phone)).toMatch(/flex-wrap:\s*wrap/);
    expect(rule(".t.bill-list .stage", phone)).toMatch(/white-space:\s*normal/);
  });
});

describe("the list panel while the next list loads", () => {
  const menus: BillFilterMenus = { legislatures: [], chambers: [], sessions: [], billTypes: [], subjects: [], sponsors: [] };

  it("keeps the old bill rows in the panel, dimmed", () => {
    const html = renderToStaticMarkup(
      <BillFilterPanel
        filters={parseBillFilters({}).filters}
        typed={{ from: "", to: "" }}
        errors={[]}
        menus={menus}
        sentence="12 bills."
        clearHref={null}
      >
        {rows}
      </BillFilterPanel>,
    );
    expect(html).toMatch(/<section class="list-panel"[^>]*aria-busy="true"/);
    expect(html).toContain("Old row title");
    expect(rule('.list-panel[aria-busy="true"]')).toMatch(/opacity:\s*0\.55/);
  });

  it("keeps the old people and order rows in their panels", () => {
    const people = renderToStaticMarkup(
      <PeopleFilterPanel
        current={{}}
        legislatures={[]}
        showChamber={false}
        committees={[]}
        sorts={[{ value: "name", label: "Name" }]}
        sentence="12 members."
        clearHref={null}
        className="people-filters"
      >
        {rows}
      </PeopleFilterPanel>,
    );
    expect(people).toMatch(/<section[^>]*class="list-panel"[^>]*aria-busy="true"/);
    expect(people).toContain("Old row title");
    const panel = source("components/OrderFilters.tsx");
    expect(panel).toMatch(/<ListPanel[^>]*pending=\{pending\}/);
    expect(typeof OrderFilterPanel).toBe("function");
  });
});

/** A node of an EXPLAIN (FORMAT JSON) plan. */
type PlanNode = {
  "Node Type": string;
  "Relation Name"?: string;
  "Index Name"?: string;
  "Actual Rows"?: number;
  "Actual Loops"?: number;
  "Rows Removed by Filter"?: number;
  "Rows Removed by Index Recheck"?: number;
  Plans?: PlanNode[];
};
const nodes = (n: PlanNode): PlanNode[] => [n, ...(n.Plans ?? []).flatMap(nodes)];

/** The statements `fn` sends through `client`, with their values. */
async function recorded(client: Client, fn: (c: ClientBase) => Promise<unknown>): Promise<{ text: string; values: unknown[] }[]> {
  const seen: { text: string; values: unknown[] }[] = [];
  const spy = new Proxy(client, {
    get(target, prop, receiver) {
      if (prop === "query") {
        return (text: string | QueryConfig, values?: unknown[]) => {
          seen.push({ text: typeof text === "string" ? text : text.text, values: values ?? [] });
          return target.query(text as string, values);
        };
      }
      return Reflect.get(target, prop, receiver);
    },
  });
  await fn(spy);
  return seen;
}

describe("a total with one legislature not yet counted", () => {
  const t = tag();
  const counted = { id: `ocd-jurisdiction/test:k317a-${t}/government`, abbr: `ka${t}` };
  const fresh = { id: `ocd-jurisdiction/test:k317b-${t}/government`, abbr: `kb${t}` };
  const both = [counted.id, fresh.id];
  let web: Client;
  let c: Client;

  beforeAll(async () => {
    web = await webClient();
    c = await admin();
    for (const [i, j] of [counted, fresh].entries()) {
      await c.query(
        `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
         values ($1, 'district', $2, $3, 'America/Los_Angeles', 'Test Legislature')`,
        [j.id, `Test ${t} ${i}`, j.abbr],
      );
      await c.query(
        `insert into core.chambers (id, jurisdiction_id, kind, name, member_title) values
         ($1 || '-lower', $2, 'lower', 'House', 'Representative'), ($1 || '-upper', $2, 'upper', 'Senate', 'Senator')`,
        [`k317-${t}-${i}`, j.id],
      );
      const session = (
        await c.query<{ id: string }>(
          `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
           values ($1, '2099-2100', '2099-2100 session', 'biennium', true, '2099-01-11') returning id`,
          [j.id],
        )
      ).rows[0]!.id;
      // 3,000 bills in the counted legislature, enough that reading them all would show in a plan,
      // and two in the new one; each legislature's bills carry a type of its own.
      await c.query(
        `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title,
                                 classification, stage, content_hash, changed_at)
         select $1, $2, $3 || case when n % 2 = 0 then '-lower' else '-upper' end, 'HB', n, 'HB ' || n, 'Bill ' || n,
                array[$4], 'introduced', '\\x00', now()
           from generate_series(1, $5::int) n`,
        [j.id, session, `k317-${t}-${i}`, i === 0 ? `k317 stored ${t}` : `k317 live ${t}`, i === 0 ? 3000 : 2],
      );
    }
    // ml.bill_counts is the dashboards job's (decision 0148); a made-up count shows it is read.
    await c.query(
      `insert into ml.bill_counts (session_id, jurisdiction_id, bills, bill_types, counted_at)
       select s.id, s.jurisdiction_id, 900, array[$2], now() from core.sessions s where s.jurisdiction_id = $1`,
      [counted.id, `k317 stored ${t}`],
    );
  });

  afterAll(async () => {
    await web?.end();
    if (!c) return;
    try {
      await c.query("delete from ml.bill_counts where jurisdiction_id = any($1)", [both]);
      await c.query("delete from core.bills where jurisdiction_id = any($1)", [both]);
      await c.query("delete from core.sessions where jurisdiction_id = any($1)", [both]);
      await c.query("delete from core.chambers where jurisdiction_id = any($1)", [both]);
      await c.query("delete from core.jurisdictions where id = any($1)", [both]);
    } finally {
      await c.end();
    }
  });

  it("adds a live count of the new legislature to the stored count of the other", async () => {
    expect(await countBills(web, { abbrs: [counted.abbr, fresh.abbr] })).toBe(900 + 2);
    expect(await countBills(web, { abbrs: [fresh.abbr] })).toBe(2);
    expect(await countBills(web, { abbrs: [counted.abbr] })).toBe(900);
    // One session with no stored count is counted live.
    expect(await countBills(web, { abbrs: [fresh.abbr], session: "2099-2100" })).toBe(2);
    expect(await countBills(web, { abbrs: [counted.abbr], session: "2099-2100" })).toBe(900);
  });

  it("offers the bill types of both: stored for one, live for the other", async () => {
    const types = await billTypesWithBills(web);
    expect(types).toContain(`k317 stored ${t}`);
    expect(types).toContain(`k317 live ${t}`);
  });

  it("reads no bill of the counted legislature", async () => {
    const sent = await recorded(web, (client) => countBills(client, { abbrs: [counted.abbr, fresh.abbr] }));
    // The appointment count is the one read that may touch the counted legislature's own bills:
    // those records are rare, so its classification index is cheap (K-596, decision 0624).
    const counts = sent.filter(
      (q) => /core\.bills/.test(q.text) && !q.text.includes("classification && array['appointment']"),
    );
    expect(counts.length).toBeGreaterThan(0);
    // A tiny test table would be read whole; turn the whole reads off so the plan shows which
    // index entries the count needs.
    await c.query("analyze core.bills");
    await c.query("begin");
    try {
      await c.query("set local enable_seqscan = off");
      await c.query("set local enable_bitmapscan = off");
      for (const q of counts) {
        const plan = (await c.query<{ "QUERY PLAN": [{ Plan: PlanNode }] }>(`explain (analyze, format json) ${q.text}`, q.values))
          .rows[0]!["QUERY PLAN"][0].Plan;
        const bills = nodes(plan).filter((n) => n["Relation Name"] === "bills");
        expect(bills.length).toBeGreaterThan(0);
        for (const n of bills) {
          expect(n["Node Type"], JSON.stringify(plan)).not.toMatch(/Seq Scan/);
          const read =
            (n["Actual Rows"] ?? 0) * (n["Actual Loops"] ?? 1) +
            (n["Rows Removed by Filter"] ?? 0) +
            (n["Rows Removed by Index Recheck"] ?? 0);
          // Only the new legislature's two bills.
          expect(read, JSON.stringify(plan)).toBeLessThanOrEqual(2);
        }
      }
    } finally {
      await c.query("rollback");
    }
  });

  it("counts a chamber with its index in place (migration k317_runs_finished_idx)", async () => {
    expect(await countBills(web, { abbrs: [counted.abbr], chamber: "upper" })).toBe(1500);
    // The plan on 400,000 seeded bills, an index-only scan of this index, is in decision 0390; on
    // a table this small the planner reads every bill whatever the indexes.
    const def = (
      await c.query<{ def: string }>("select indexdef as def from pg_indexes where schemaname = 'core' and indexname = 'bills_chamber_session'")
    ).rows[0]?.def;
    expect(def).toMatch(/ON core\.bills USING btree \(origin_chamber_id, session_id, jurisdiction_id\) WHERE \(removed_at IS NULL\)/);
  });
});

describe("the source line's index", () => {
  it("reads each adapter's latest succeeded run from runs_succeeded_finished", async () => {
    const c = await admin();
    try {
      await c.query("begin");
      await c.query("set local enable_seqscan = off");
      const plan = (
        await c.query<{ "QUERY PLAN": [{ Plan: PlanNode }] }>(
          `explain (format json) select (select max(r.finished_at) from ingest.runs r
                                          where r.adapter = $1 and r.status = 'succeeded')`,
          ["openstates"],
        )
      ).rows[0]!["QUERY PLAN"][0].Plan;
      expect(nodes(plan).some((n) => n["Index Name"] === "runs_succeeded_finished")).toBe(true);
      // The page sends this shape (one probe an adapter), not a group over every run.
      expect(source("app/(public)/bills/(index)/page.tsx")).toMatch(
        /select max\(r\.finished_at\) from ingest\.runs r\s+where r\.adapter = a\.adapter and r\.status = 'succeeded'/,
      );
    } finally {
      await c.query("rollback");
      await c.end();
    }
  });
});
