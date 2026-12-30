// K-967 (decision 0866): the /bills page renders the search marks, the matched line, the
// "too many to rank" note, and the Best match menu item only with search words. Its shared cache
// entry is versioned for the added marks and order, and a pre-deploy entry is still read safely.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import type { ReactNode } from "react";
import type { Client } from "pg";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { listCacheKey, NO_FILTERS } from "@/lib/bill-filters";
import { admin, tag } from "./fixtures";

const state = vi.hoisted(() => ({ oldList: null as unknown }));

vi.mock("@/lib/cache", async (orig) => {
  const real = await orig<typeof import("@/lib/cache")>();
  return {
    ...real,
    sharedRead: (async (key, read, opts) => {
      if (state.oldList !== null && key[0] === "bills-v2") return state.oldList;
      return real.sharedRead(key, read, opts);
    }) as typeof real.sharedRead,
  };
});
vi.mock("next/cache", async (orig) => ({ ...(await orig<object>()), revalidatePath: () => {} }));
vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => null }));
vi.mock("@/lib/data/reps", async (orig) => ({ ...(await orig<object>()), readDistrictCookie: async () => null }));
vi.mock("next/navigation", async (orig) => ({
  ...(await orig<object>()),
  useRouter: () => ({ push: () => {}, refresh: () => {}, replace: () => {} }),
  usePathname: () => "/bills",
  useSearchParams: () => new URLSearchParams(),
}));

const t = tag();
const AB = "qu";
const JID = `ocd-jurisdiction/test:k967-page-${t}/government`;
const UNRANKED = `unranked${t}`;
const ids: Record<string, string> = {};
let c: Client;

const html = async (sp: Record<string, string>) => {
  const { default: Page } = await import("@/app/(public)/bills/(index)/page");
  return renderToStaticMarkup((await Page({ searchParams: Promise.resolve(sp) })) as ReactNode);
};

beforeAll(async () => {
  c = await admin();
  await c.query(
    `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
     values ($1, 'territory', $2, $3, 'America/Chicago', 'Test Legislature')`,
    [JID, `K-967 page ${t}`, AB],
  );
  await c.query(
    `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats)
     values ($1, $2, 'lower', 'House', 'Representative', 99)`,
    [`k967-page-${t}-lower`, JID],
  );
  const session = (
    await c.query<{ id: string }>(
      `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
       values ($1, '2025-2026', '2025-2026 Legislature', 'biennium', true, '2025-01-06') returning id`,
      [JID],
    )
  ).rows[0]!.id;
  const add = async (key: string, n: number, title: string, description: string | null, subjects: string[]) => {
    ids[key] = (
      await c.query<{ id: string }>(
        `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier,
                                 title, description, subjects, stage, introduced_on, last_action_on, content_hash, changed_at)
         values ($1, $2, $3, 'HB', $4::int, 'HB ' || $4::int, $5, $6, $7, 'in_committee', '2025-03-25', '2025-04-09', '\\x00', now())
         returning id`,
        [JID, session, `k967-page-${t}-lower`, n, title, description, subjects],
      )
    ).rows[0]!.id;
  };
  await add("title", 10, "Concerning prescription drug prices", null, []);
  await add(
    "description",
    11,
    "Concerning ferry schedules",
    "Requires health plans to cover acupuncture when a prescription is written by a physician.",
    [],
  );
  await add("subjects", 12, "Concerning ferry fares", null, ["Prescriptions", "Pharmacy", "Insurance"]);
  await add("plain", 13, "Concerning bridge tolls", null, []);
  await c.query(
    `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier,
                             title, stage, introduced_on, last_action_on, content_hash, changed_at)
     select $1, $2, $3, 'SB', 1000 + g, 'SB ' || (1000 + g), 'Concerning ' || $4 || ' measure ' || g,
            'in_committee', '2025-03-25', '2025-04-09', '\\x00', now()
       from generate_series(1, 2001) g`,
    [JID, session, `k967-page-${t}-lower`, UNRANKED],
  );
}, 60_000);

afterAll(async () => {
  await c.query("delete from core.bills where jurisdiction_id = $1", [JID]);
  await c.query("delete from core.sessions where jurisdiction_id = $1", [JID]);
  await c.query("delete from core.chambers where jurisdiction_id = $1", [JID]);
  await c.query("delete from core.jurisdictions where id = $1", [JID]);
  await c.end();
});

beforeEach(() => {
  state.oldList = null;
});

describe("/bills rendered", () => {
  it("marks the title, description and matching subjects, and not a non-matching subject", async () => {
    const page = await html({ state: AB, q: "prescription" });
    expect(page).toContain("Concerning <b class=\"match\">prescription</b> drug prices");
    expect(page).toMatch(/class="match-line">Description:[\s\S]*?<b class="match">prescription<\/b>/);
    // The excerpt starts only a few words before the match, so the bold word shows in two lines.
    const descLine = /class="match-line">Description:([\s\S]*?)<\/span>/.exec(page)?.[1] ?? "";
    expect(descLine).toContain('<b class="match">prescription</b>');
    const before = (descLine.split('<b class="match">')[0] ?? "").replace(/<[^>]+>/g, " ").trim().split(/\s+/).filter(Boolean);
    expect(before.length).toBeLessThanOrEqual(4);
    const subjectsLine = /class="match-line">Subjects:[\s\S]*?<\/span>/.exec(page)?.[0] ?? "";
    expect(subjectsLine).toContain('<b class="match">Prescriptions</b>');
    expect(subjectsLine).not.toMatch(/Pharmacy|Insurance/);
  });

  it("marks a bill-number match in bold", async () => {
    const page = await html({ state: AB, q: "HB 10" });
    expect(page).toContain("<b class=\"match\">HB 10</b>");
  });

  it("shows Best match in the sort menu only with search words", async () => {
    const without = await html({ state: AB });
    expect(without).toContain('aria-label="Sort by"');
    expect(without).not.toContain("Best match");
    const withWords = await html({ state: AB, q: "prescription" });
    expect(withWords).toContain("<option value=\"best\">Best match</option>");
  });

  it("shows the too-many-to-rank note when Best match falls back to latest action", async () => {
    const page = await html({ state: AB, q: UNRANKED, sort: "best" });
    expect(page).toContain(
      "Too many bills match to rank by best match, so they are shown with latest action first. Add a word or filter to rank them.",
    );
  });

  it("shows Latest action as the current sort when the list is too large to rank", async () => {
    const page = await html({ state: AB, q: UNRANKED, sort: "best" });
    expect(page).toContain('<option value="latest" selected="">Latest action</option>');
    expect(page).not.toContain('<option value="best" selected="">Best match</option>');
    expect(page).toContain('<option value="best">Best match</option>');
    expect(page).toContain(
      "Too many bills match to rank by best match, so they are shown with latest action first. Add a word or filter to rank them.",
    );
    const ranked = await html({ state: AB, q: "prescription", sort: "best" });
    expect(ranked).toContain('<option value="best" selected="">Best match</option>');
    expect(ranked).not.toContain('<option value="latest" selected="">Latest action</option>');
  });

  it("reads a pre-deploy cached list without marks or order safely", async () => {
    expect(listCacheKey(NO_FILTERS, null)![0]).not.toBe("bills");
    state.oldList = {
      bills: [
        {
          id: ids.plain!,
          identifier: "HB 13",
          title: "Concerning bridge tolls",
          stage: "in_committee",
          introducedOn: "2025-03-25",
          lastActionOn: "2025-04-09",
          lastAction: null,
          abbr: AB,
          path: `/bills/${AB}/2025-2026/hb-13`,
        },
      ],
      more: false,
      sources: [],
      fallback: null,
      sponsors: [],
    };
    const page = await html({ state: AB });
    expect(page).toContain("Concerning bridge tolls");
    expect(page).toContain("HB 13");
  });

  it("clamps the matched line to two wrapping lines", () => {
    const css = readFileSync(join(__dirname, "../app/styles/bills.css"), "utf8");
    const rule = /\.t\.bill-list \.match-line \{([^}]*)\}/.exec(css)?.[1] ?? "";
    expect(rule).toContain("-webkit-line-clamp: 2");
    expect(rule).toContain("overflow-wrap: anywhere");
    expect(rule).not.toContain("white-space: nowrap");
  });
});
