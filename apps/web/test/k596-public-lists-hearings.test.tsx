// K-596 (decision 0624): appointments stay out of the default bill and vote lists, floor sessions
// stay out of "Hearings you can speak at", a hearing with no posted time says so, long agendas fold,
// and a confirmation vote says Confirmed. The reads are checked against the SQL they build with a
// fake client; the pages render from rows placed in the shared cache, so these tests need no rows.
import { renderToStaticMarkup } from "react-dom/server";
import type { ClientBase } from "pg";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("notFound");
  },
  redirect: (to: string) => {
    throw new Error(`redirect ${to}`);
  },
  permanentRedirect: (to: string) => {
    throw new Error(`redirect ${to}`);
  },
  useRouter: () => ({ push: () => {}, replace: () => {}, refresh: () => {} }),
  usePathname: () => "/",
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/lib/data/reps", async (orig) => ({ ...(await orig<object>()), readDistrictCookie: async () => null }));

const shared = vi.hoisted(() => ({ hearings: null as unknown, votes: null as unknown }));
vi.mock("@/lib/cache", async (orig) => ({
  ...(await orig<object>()),
  sharedRead: async (key: unknown[]) => {
    if (key[0] === "legislature-codes") return ["oh", "us", "wa"];
    if (key[0] === "jurisdiction") {
      const data = shared.hearings as { state?: unknown } | null;
      return data?.state ?? null;
    }
    if (key[0] === "hearings") return shared.hearings;
    if (key[0] === "floor-votes") return shared.votes;
    return null;
  },
}));

import { BillFilterPanel } from "@/components/BillFilters";
import { HearingFilterPanel } from "@/components/HearingFilters";
import { OrderFilterPanel } from "@/components/OrderFilters";
import { NO_FILTERS } from "@/lib/bill-filters";
import { listBills, takesTestimony, hearingTime, type FloorVoteRow, type HearingRow } from "@/lib/data/public";
import { floorVotePage } from "@/lib/data/floorVotes";
import HearingsPage from "@/app/(public)/hearings/page";
import FloorVotesPage from "@/app/(public)/votes/page";

/** A client that answers the few reads a test asks and records every statement it saw. */
function fakeClient(answer: (sql: string) => unknown = () => ({ rows: [], rowCount: 0 })) {
  const seen: { sql: string; params: unknown[] }[] = [];
  const client = {
    query: async (sql: string, params: unknown[] = []) => {
      seen.push({ sql, params });
      return answer(sql);
    },
  } as unknown as ClientBase;
  return { client, seen };
}

const OHIO = {
  id: "ocd-jurisdiction/country:us/state:oh/government",
  abbr: "oh",
  name: "Ohio",
  legislatureName: "Ohio General Assembly",
  timezone: "America/New_York",
};

function hearing(n: number, over: Partial<HearingRow> = {}): HearingRow {
  return {
    id: `01900000-0000-7000-8000-00000000${String(n).padStart(4, "0")}`,
    sourceKey: `k${n}`,
    day: "2026-12-02",
    time: "9:00 AM EST",
    startsAt: new Date("2026-12-02T14:00:00Z"),
    timeZone: "America/New_York",
    kind: "committee",
    committeeId: "01900000-0000-7000-8000-0000000c0001",
    committeeName: "Health",
    chamberName: "Senate",
    location: "Room 1",
    status: "scheduled",
    agendaUrl: null,
    abbr: "oh",
    items: [],
    adapter: "oh",
    asOf: null,
    ...over,
  };
}

function item(n: number): HearingRow["items"][number] {
  return {
    billId: `bill-${n}`,
    identifier: `HB ${n}`,
    path: `/bills/oh/136/hb-${n}`,
    title: `Bill ${n}`,
    kind: "other",
    description: null,
    baseNumber: n,
    session: "136",
  };
}

function hearingData(hearings: HearingRow[]) {
  return {
    state: OHIO,
    hearings,
    links: [{ kind: "testimony_signup", urlPattern: "https://oh.example.gov/testify/{hearing}" }],
    states: [{ ...OHIO, kind: "state" }],
    today: "2026-12-02",
    from: null,
    to: null,
    read: null,
    menus: { chambers: [{ kind: "lower", name: "House" }, { kind: "upper", name: "Senate" }], committees: [] },
  };
}

const render = (node: unknown) => renderToStaticMarkup(node as React.ReactElement);

describe("appointments in the public lists", () => {
  it("leaves appointments out of the bill list unless its type asks for them", async () => {
    const plain = fakeClient();
    await listBills(plain.client, { abbrs: ["wa"], limit: 1 });
    expect(plain.seen.some((s) => s.sql.includes("not coalesce(b.classification && array['appointment'], false)"))).toBe(true);

    const asked = fakeClient();
    await listBills(asked.client, { abbrs: ["wa"], billTypes: ["appointment"], limit: 1, plan: "sort" });
    const sql = asked.seen.map((s) => s.sql).join("\n");
    expect(sql).toContain("b.classification && $");
    expect(sql).not.toContain("not coalesce(b.classification && array['appointment'], false)");

    // Searching for an appointment by its number or name finds it.
    const searched = fakeClient();
    await listBills(searched.client, { abbrs: ["wa"], q: "SGA 9171", limit: 1 });
    expect(searched.seen.map((s) => s.sql).join("\n")).not.toContain("not coalesce(b.classification && array['appointment'], false)");
  });

  it("leaves appointments out of /votes and shows them under its Appointments control", async () => {
    const answer = (sql: string) =>
      /select id from core\.chambers/.test(sql)
        ? { rows: [{ id: "wa-lower" }], rowCount: 1 }
        : /select id from core\.bills/.test(sql)
          ? { rows: [{ id: "appointment-bill" }], rowCount: 1 }
          : { rows: [{ n: 0 }], rowCount: 1 };
    const plain = fakeClient(answer);
    await floorVotePage(plain.client, "ocd-jurisdiction/wa", {});
    const plainSql = plain.seen.map((s) => s.sql).join("\n");
    expect(plainSql).toContain("(v.bill_id is null or not (v.bill_id = any($2::uuid[])))");

    const asked = fakeClient(answer);
    await floorVotePage(asked.client, "ocd-jurisdiction/wa", { kind: "appointments" });
    const askedSql = asked.seen.map((s) => s.sql).join("\n");
    expect(askedSql).toContain("v.bill_id = any($2::uuid[])");
    expect(askedSql).not.toContain("v.bill_id is null or not");
  });
});

describe("hearings and their times", () => {
  it("never counts a floor session as one you can speak at, even with a public hearing line", () => {
    const floor = { status: "scheduled", kind: "floor", items: [item(1), { ...item(2), kind: "public_hearing" }] };
    expect(takesTestimony(floor)).toBe(false);
    expect(takesTestimony({ ...floor, kind: "committee" })).toBe(true);
  });

  it("shows a hearing with no posted time as Time not posted, not midnight", () => {
    expect(hearingTime(new Date("2026-12-02T05:00:00Z"), "America/New_York")).toBe("Time not posted");
    expect(hearingTime(new Date("2026-12-02T14:00:00Z"), "America/New_York")).toBe("9:00 AM EST");
  });

  it("shows five bills of a seven-bill agenda and folds the rest under Show all 7 bills", async () => {
    shared.hearings = hearingData([hearing(1, { items: Array.from({ length: 7 }, (_, i) => item(i + 1)) })]);
    const html = render(
      await (HearingsPage as unknown as (p: unknown) => Promise<React.ReactElement>)({
        searchParams: Promise.resolve({ state: "oh" }),
      }),
    );
    const agendaAt = html.indexOf('<ul class="plain-list agenda');
    const first = html.slice(agendaAt, html.indexOf("<details", agendaAt));
    expect((first.match(/<li/g) ?? []).length).toBe(5);
    expect(html).toContain("Show all 7 bills");
  });

  it("notes floor sessions once, above the first one, and drops the Other tag", async () => {
    shared.hearings = hearingData([
      hearing(1, { kind: "committee", items: [item(1)] }),
      hearing(2, { kind: "floor", committeeId: null, committeeName: null, time: "Time not posted", items: [item(2)] }),
    ]);
    const html = render(
      await (HearingsPage as unknown as (p: unknown) => Promise<React.ReactElement>)({
        searchParams: Promise.resolve({ state: "oh" }),
      }),
    );
    expect(html.match(/Floor sessions are listed here, but the public cannot testify at them\./g)?.length).toBe(1);
    expect(html).toContain("Time not posted");
    expect(html).not.toContain('<span class="note">Other</span>');
  });
});

describe("the vote and filter markup", () => {
  function vote(over: Partial<FloorVoteRow> = {}): FloorVoteRow {
    return {
      id: "01a20000-0000-7000-8000-000000000001",
      chamberId: "wa-upper",
      chamberName: "Senate",
      chamberSeats: 49,
      committeeName: null,
      votedOn: "2026-03-02",
      motion: "The Appointment be Confirmed",
      motionKind: "other",
      threshold: "other",
      recordKind: "roll_call",
      result: null,
      reportedCounts: {},
      countsMatch: true,
      adapter: null,
      asOf: null,
      billIdentifier: "Appointment SGA 9171",
      billPath: "/bills/wa/2025-2026/sga-9171",
      appointment: true,
      aye: 30,
      nay: 19,
      casts: 49,
      ...over,
    } as FloorVoteRow;
  }

  const state = {
    id: "ocd-jurisdiction/country:us/state/wa/government",
    abbr: "wa",
    name: "Washington",
    legislatureName: "Washington State Legislature",
    timezone: "America/Los_Angeles",
  };

  async function votesPage(rows: FloorVoteRow[]): Promise<string> {
    shared.votes = { state, chambers: [], chamber: null, rows, total: rows.length, page: 1, limit: 50, states: [state], read: null };
    return render(
      await (FloorVotesPage as unknown as (p: unknown) => Promise<React.ReactElement>)({
        searchParams: Promise.resolve({ state: "wa" }),
      }),
    );
  }

  it("shows Confirmed and Not confirmed for confirmation votes", async () => {
    expect(await votesPage([vote(), vote({ id: "vote-2", aye: 10, nay: 30 })])).toContain(
      '<span class="result-ok">Confirmed</span>',
    );
    expect(await votesPage([vote({ id: "vote-3", aye: 10, nay: 30 })])).toContain(
      '<span class="result-bad">Not confirmed</span>',
    );
  });

  it("uses date fields with labels on the bills, hearings, and orders filters", () => {
    const bills = render(
      <BillFilterPanel
        filters={NO_FILTERS}
        typed={{ from: "", to: "" }}
        errors={[]}
        menus={{ legislatures: [], chambers: [], sessions: [], billTypes: [], subjects: [], sponsors: [] }}
        sentence="Bills"
        clearHref={null}
      >
        <p>List</p>
      </BillFilterPanel>,
    );
    const from = /<input[^>]*\bid="from"[^>]*>/.exec(bills)?.[0] ?? "";
    const to = /<input[^>]*\bid="to"[^>]*>/.exec(bills)?.[0] ?? "";
    expect(from).toContain('type="date"');
    expect(to).toContain('type="date"');
    expect(bills).toContain('for="from">Last action from</label>');
    expect(bills).toContain('for="to" class="sr-only">Last action to</label>');

    const hearings = render(
      <HearingFilterPanel
        state={undefined}
        filters={{ view: "upcoming", chamber: null, committee: null, statuses: [], withBill: false, q: "", from: null, to: null }}
        typed={{ from: "", to: "" }}
        errors={[]}
        menus={{ chambers: [], committees: [] }}
        sentence="Hearings"
        clearHref={null}
      >
        <p>List</p>
      </HearingFilterPanel>,
    );
    expect(/<input[^>]*\bid="hearing-from"[^>]*>/.exec(hearings)?.[0]).toContain('type="date"');
    expect(/<input[^>]*\bid="hearing-to"[^>]*>/.exec(hearings)?.[0]).toContain('type="date"');
    expect(hearings).toContain('for="hearing-to" class="sr-only">Dates to</label>');

    const orders = render(
      <OrderFilterPanel
        current={{}}
        typed={{ from: "", to: "" }}
        places={[]}
        statuses={[]}
        sorts={[]}
        sentence="Orders"
        clearHref={null}
        errors={[]}
      >
        <p>List</p>
      </OrderFilterPanel>,
    );
    expect(/<input[^>]*\bid="eo-from"[^>]*>/.exec(orders)?.[0]).toContain('type="date"');
    expect(/<input[^>]*\bid="eo-to"[^>]*>/.exec(orders)?.[0]).toContain('type="date"');
  });
});
