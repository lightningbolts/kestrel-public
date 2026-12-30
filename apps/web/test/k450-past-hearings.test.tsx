// K-450 (decision 0506): past hearings, and hearings linked both ways, against the local database.
// One stand-in legislature (kind 'territory', an abbreviation no real legislature uses) holds two
// committees, three bills, and hearings from 400 days ago to two days ahead. The tests read the
// data functions, the bill page, the committee page, and the site search.
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { admin, tag } from "./fixtures";
import { pastHearingCount, pastHearings, publicBill, upcomingHearings, withPublic } from "@/lib/data/public";
import { searchAll } from "@/lib/data/search";
import { isPastHearing } from "@/lib/hearing-filters";

vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => null }));
vi.mock("@/lib/data/reps", async (orig) => ({ ...(await orig<object>()), readDistrictCookie: async () => null }));
vi.mock("next/navigation", async (orig) => ({
  ...(await orig<object>()),
  useRouter: () => ({ push: () => {}, refresh: () => {}, replace: () => {} }),
  usePathname: () => "/",
  useSearchParams: () => new URLSearchParams(),
}));

const t = tag();
const AB = "qh";
const JID = `ocd-jurisdiction/test:k450-${t}/government`;
const LOWER = `k450-${t}-lower`;
const UPPER = `k450-${t}-upper`;
const ids: Record<string, string> = {};
const HOUR = 3_600_000;
const DAY = 24 * HOUR;
const now = Date.now();

beforeAll(async () => {
  const c = await admin();
  try {
    await c.query(
      `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
       values ($1, 'territory', $2, $3, 'America/Chicago', 'Test Legislature')`,
      [JID, `K-450 ${t}`, AB],
    );
    await c.query(
      `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats) values
       ($1, $3, 'lower', 'House', 'Representative', 99), ($2, $3, 'upper', 'Senate', 'Senator', 33)`,
      [LOWER, UPPER, JID],
    );
    const session = (
      await c.query<{ id: string }>(
        `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
         values ($1, '2025-2026', '2025-2026 Legislature', 'biennium', true, '2025-01-06') returning id`,
        [JID],
      )
    ).rows[0]!.id;
    for (const [n, title] of [
      [41, `Concerning quokka${t} habitat`],
      [42, "Concerning ferry schedules"],
      [43, "Concerning school levies"],
    ] as const) {
      ids[`HB ${n}`] = (
        await c.query<{ id: string }>(
          `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier,
                                   title, stage, introduced_on, last_action_on, content_hash, changed_at)
           values ($1, $2, $3, 'HB', $4, $5, $6, 'in_committee', '2025-03-25', '2026-02-20', '\\x00', now()) returning id`,
          [JID, session, LOWER, n, `HB ${n}`, title],
        )
      ).rows[0]!.id;
    }
    for (const [key, name, chamber] of [
      ["fish", `Zebrafish${t} Fisheries`, LOWER],
      ["ways", "Ways and Means", UPPER],
    ] as const) {
      ids[key] = (
        await c.query<{ id: string }>(
          `insert into core.committees (jurisdiction_id, chamber_id, name) values ($1, $2, $3) returning id`,
          [JID, chamber, name],
        )
      ).rows[0]!.id;
    }
    // name, start, status, committee, chamber, agenda (bill and item kind, or a description).
    const hearings: [string, number, string, string, string, [string | null, string, string?][]][] = [
      ["next", now + 2 * DAY, "scheduled", "fish", LOWER, [["HB 41", "public_hearing"]]],
      ["soon", now - 1 * HOUR, "scheduled", "fish", LOWER, [["HB 41", "public_hearing"]]],
      ["today", now - 5 * HOUR, "scheduled", "ways", UPPER, [["HB 42", "public_hearing"]]],
      ["held", now - 2 * DAY, "held", "fish", LOWER, [["HB 41", "public_hearing"], ["HB 42", "executive_action"]]],
      ["cancelled", now - 10 * DAY, "cancelled", "fish", LOWER, [["HB 41", "public_hearing"]]],
      ["old", now - 400 * DAY, "scheduled", "ways", UPPER, [[null, "work_session", "Briefing on ferry docks"]]],
    ];
    for (const [name, at, status, committee, chamber, items] of hearings) {
      const h = (
        await c.query<{ id: string }>(
          `insert into core.hearings (jurisdiction_id, session_id, chamber_id, committee_id, starts_at, status, source_key, content_hash)
           values ($1, $2, $3, $4, $5, $6, $7, '\\x00') returning id`,
          [JID, session, chamber, ids[committee], new Date(at), status, `k450-${t}-${name}`],
        )
      ).rows[0]!.id;
      ids[name] = h;
      for (const [i, [bill, kind, description]] of items.entries()) {
        await c.query(
          `insert into core.hearing_items (hearing_id, ordinal, bill_id, item_kind, description) values ($1, $2, $3, $4, $5)`,
          [h, i + 1, bill ? ids[bill] : null, kind, description ?? null],
        );
      }
    }
  } finally {
    await c.end();
  }
});

afterAll(async () => {
  const c = await admin();
  try {
    await c.query("delete from core.hearings where jurisdiction_id = $1", [JID]);
    await c.query("delete from core.committees where jurisdiction_id = $1", [JID]);
    await c.query("delete from core.bills where jurisdiction_id = $1", [JID]);
    await c.query("delete from core.sessions where jurisdiction_id = $1", [JID]);
    await c.query("delete from core.chambers where jurisdiction_id = $1", [JID]);
    await c.query("delete from core.jurisdictions where id = $1", [JID]);
  } finally {
    await c.end();
  }
});

const names = (rows: { id: string }[]) => rows.map((r) => Object.keys(ids).find((k) => ids[k] === r.id) ?? r.id);
const html = async (page: Promise<unknown>) => renderToStaticMarkup((await page) as React.ReactElement);

describe("the Past list", () => {
  it("lists only hearings that already happened, newest first", async () => {
    const rows = await withPublic((c) => pastHearings(c, { abbr: AB }));
    expect(names(rows)).toEqual(["today", "held", "cancelled", "old"]);
    for (const r of rows) expect(new Date(r.startsAt).getTime()).toBeLessThan(now - 3 * HOUR + 60_000);
  });

  it("meets the upcoming list with no gap and no overlap", async () => {
    const [up, past] = await withPublic(async (c) => [await upcomingHearings(c, { abbr: AB, days: 7 }), await pastHearings(c, { abbr: AB })]);
    expect(names(up)).toEqual(["soon", "next"]);
    expect(names(up).filter((n) => names(past).includes(n))).toEqual([]);
    expect(isPastHearing(new Date(now - 5 * HOUR))).toBe(true);
    expect(isPastHearing(new Date(now - 1 * HOUR))).toBe(false);
  });

  it("pages by keyset: the next page starts after the last row shown", async () => {
    const first = await withPublic((c) => pastHearings(c, { abbr: AB, limit: 2 }));
    expect(names(first)).toEqual(["today", "held"]);
    const second = await withPublic((c) => pastHearings(c, { abbr: AB, limit: 2, after: first[1]!.id }));
    expect(names(second)).toEqual(["cancelled", "old"]);
  });

  it("takes every filter: committee, chamber, status, bills on the agenda, dates, and search words", async () => {
    const run = (o: Parameters<typeof pastHearings>[1]) => withPublic((c) => pastHearings(c, { abbr: AB, ...o })).then(names);
    expect(await run({ committeeId: ids.fish })).toEqual(["held", "cancelled"]);
    expect(await run({ chamber: "upper" })).toEqual(["today", "old"]);
    expect(await run({ statuses: ["held", "cancelled"] })).toEqual(["held", "cancelled"]);
    expect(await run({ withBill: true })).toEqual(["today", "held", "cancelled"]);
    const day = (ms: number) => new Date(ms).toLocaleDateString("en-CA", { timeZone: "America/Chicago" });
    expect(await run({ fromDay: day(now - 30 * DAY) })).toEqual(["today", "held", "cancelled"]);
    expect(await run({ toDay: day(now - 30 * DAY) })).toEqual(["old"]);
    // The committee's name, a bill number written any way, or words in an agenda bill's title.
    expect(await run({ q: `zebrafish${t}` })).toEqual(["held", "cancelled"]);
    expect(await run({ q: "hb42" })).toEqual(["today", "held"]);
    expect(await run({ q: "H.B. 42" })).toEqual(["today", "held"]);
    expect(await run({ q: `quokka${t}` })).toEqual(["held", "cancelled"]);
    expect(await run({ q: "ferry schedules" })).toEqual(["today", "held"]);
    expect(await run({ q: "100%_" })).toEqual([]);
  });

  it("counts every matching past hearing exactly, all pages together (K-625)", async () => {
    const both = async (o: Parameters<typeof pastHearings>[1]) =>
      withPublic(async (c) => [(await pastHearings(c, { abbr: AB, ...o, limit: 1000 })).length, await pastHearingCount(c, { abbr: AB, ...o })]);
    for (const o of [{}, { committeeId: ids.fish }, { chamber: "upper" as const }, { statuses: ["held"] }, { withBill: true }, { q: "hb42" }]) {
      const [listed, counted] = await both(o);
      expect(counted, JSON.stringify(o)).toBe(listed);
    }
    // The count never stops at a page: two to a page still counts four.
    expect(await withPublic((c) => pastHearingCount(c, { abbr: AB }))).toBe(4);
  });

  it("lists each hearing's bills with their pages", async () => {
    const [held] = await withPublic((c) => pastHearings(c, { abbr: AB, statuses: ["held"] }));
    expect(held!.items.map((i) => [i.identifier, i.path, i.kind])).toEqual([
      ["HB 41", `/bills/${AB}/2025-2026/hb-41`, "public_hearing"],
      ["HB 42", `/bills/${AB}/2025-2026/hb-42`, "executive_action"],
    ]);
  });

  it("reads one committee's upcoming hearings by its id", async () => {
    const rows = await withPublic((c) => upcomingHearings(c, { committeeId: ids.ways, days: 14 }));
    expect(rows).toEqual([]);
    expect(names(await withPublic((c) => upcomingHearings(c, { committeeId: ids.fish, days: 14 })))).toEqual(["soon", "next"]);
  });
});

describe("a bill's hearings", () => {
  it("are on the bill's data: the ones ahead and the ones held", async () => {
    const page = await withPublic((c) => publicBill(c, ids["HB 41"]!));
    expect(names(page!.hearings)).toEqual(["soon", "next"]);
    expect(names(page!.pastHearings)).toEqual(["held", "cancelled"]);
  });

  it("are listed on the bill page, each linked to the hearing and its committee, with the stored status", async () => {
    const { default: BillPage } = await import("@/app/(public)/bills/[state]/[session]/[id]/page");
    const page = await html(
      BillPage({ params: Promise.resolve({ state: AB, session: "2025-2026", id: "hb-41" }), searchParams: Promise.resolve({}) }),
    );
    const section = page.slice(page.indexOf('id="hearings"'), page.indexOf('id="text"'));
    expect(section).toContain('<h2 id="hearings-h">Hearings</h2>');
    expect(section).toContain("4 hearings");
    expect(section).toContain('<p class="source">');
    // Every hearing links to its row on the hearings page; a past one to the Past list.
    expect(section).toContain(`#hearing-${ids.held}`);
    expect(section).toContain(`view=past&amp;committee=${ids.fish}`);
    expect(section).toContain(`#hearing-${ids.next}`);
    expect(section).toContain(`href="/committees/${ids.fish}"`);
    expect(section).toContain(">Held<");
    expect(section).toContain('<span class="result-bad">Cancelled</span>');
    expect(section).toContain("Public hearing");
  });

  it("are left out of a bill with none", async () => {
    const { default: BillPage } = await import("@/app/(public)/bills/[state]/[session]/[id]/page");
    const page = await html(
      BillPage({ params: Promise.resolve({ state: AB, session: "2025-2026", id: "hb-43" }), searchParams: Promise.resolve({}) }),
    );
    expect(page).not.toContain('id="hearings-h"');
  });
});

describe("a committee page", () => {
  it("shows its recent past hearings as well as its upcoming ones, with their bills linked", async () => {
    const { default: CommitteePage } = await import("@/app/(public)/committees/[id]/page");
    const page = await html(CommitteePage({ params: Promise.resolve({ id: ids.fish! }) }));
    expect(page).toContain("<h3>Upcoming hearings</h3>");
    expect(page).toContain("<h3>Past hearings</h3>");
    const recent = page.slice(page.indexOf("<h3>Past hearings</h3>"));
    expect(recent.indexOf(`#hearing-${ids.held}`)).toBeGreaterThan(-1);
    expect(recent.indexOf(`#hearing-${ids.held}`)).toBeLessThan(recent.indexOf(`#hearing-${ids.cancelled}`));
    expect(recent).toContain(`href="/bills/${AB}/2025-2026/hb-42"`);
    expect(recent).toContain(`/hearings?state=${AB}&amp;view=past&amp;committee=${ids.fish}`);
    expect(recent).toContain('<p class="source">');
  });
});

describe("the site search", () => {
  it("lists a committee's hearings, the next first, then the ones held, each linked to the hearing", async () => {
    const groups = await withPublic((c) => searchAll(c, `Zebrafish${t}`));
    const hearings = groups.find((g) => g.kind === "hearings");
    expect(hearings?.label).toBe("Hearings");
    expect(hearings!.items.map((i) => i.id)).toEqual([ids.soon, ids.next, ids.held, ids.cancelled]);
    expect(hearings!.items[2]!.href).toContain(`view=past&committee=${ids.fish}`);
    expect(hearings!.items[2]!.href).toMatch(new RegExp(`#hearing-${ids.held}$`));
    expect(hearings!.items[2]!.context).toContain("Held");
  });

  it("lists the hearings of the bills a title search finds, naming the bill", async () => {
    const groups = await withPublic((c) => searchAll(c, `quokka${t}`));
    expect(groups.map((g) => g.kind)).toContain("bills");
    const hearings = groups.find((g) => g.kind === "hearings")!;
    expect(hearings.items.map((i) => i.id)).toEqual([ids.soon, ids.next, ids.held, ids.cancelled]);
    expect(hearings.items.every((i) => i.number === "HB 41")).toBe(true);
  });
});
