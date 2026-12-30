// K-427 (decision 0485): "Highlight committee" on the people page's seat chart redraws in place. The
// chart has every committee's seats from the page, so a pick redraws the seats, the "N of M members"
// line, and the committee link with no request for the chart, and writes the address with
// history.replaceState. When the highlight is the list's own committee filter, the list follows
// through the router in a transition, back on page 1, and the last pick wins; the chart's own `hl`
// asks for nothing. With scripts off the GET form still works. The server reads one makeup entry per
// chamber, whatever committee is picked, and a full render of a U.S.-House-sized chamber with a
// committee picked stays well under a second.
//
// There is no DOM here: as in the K-326 tests, each render is a server render of the current
// address, the menu's handler is taken from its props, and the address moves the way Next.js keeps
// useSearchParams in step with replaceState.
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

/** The address the page is at, as useSearchParams reads it. */
let address = new URLSearchParams();
const replace = vi.fn();
const push = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push, replace, prefetch: () => {}, refresh: () => {} }),
  useSearchParams: () => address,
  usePathname: () => "/people",
}));
// next/form needs the app router; the stand-in writes its action and scroll choice into the markup.
vi.mock("next/form", () => ({
  default: ({ action, scroll, children, ...rest }: { action: string; scroll?: boolean; children: ReactNode }) => (
    <form action={action} data-next-form="" data-scroll={scroll === false ? "false" : "true"} {...rest}>
      {children}
    </form>
  ),
}));
// A transition runs its update at once, as React does once nothing else is pending.
vi.mock("react", async (orig) => {
  const react = await orig<typeof import("react")>();
  return { ...react, useTransition: () => [false, (fn: () => void) => fn()] as const };
});
/** The committee menu's last props, so a test can pick from it as the reader does. */
const menu = vi.hoisted(() => ({ last: null as null | { name?: string; picked: string | null; onChange?: (v: string) => void } }));
vi.mock("@/components/CommitteeSelect", async (orig) => {
  const real = await orig<typeof import("@/components/CommitteeSelect")>();
  return {
    CommitteeSelect: (props: Parameters<typeof real.CommitteeSelect>[0]) => {
      menu.last = props;
      return real.CommitteeSelect(props);
    },
  };
});
vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => null }));
// No district cookie in this request: the people page then charts Congress (K-598).
vi.mock("@/lib/data/reps", async (orig) => ({ ...(await orig<object>()), readDistrictCookie: async () => null }));

import { MakeupChart, committeeFromAddress, type Highlight } from "@/components/MakeupChart";
import { committeeIndex, highlightSeats, type CommitteeSeat, type Seat } from "@/lib/seats";
import { admin, tag } from "./fixtures";

const BASE = "https://kestrel.test";
const C = (n: number) => `0190a0b0-0000-7000-8000-${String(n).padStart(12, "0")}`;

// A 435-seat House: seat i is person P(i). Committee 1 holds seats 0 to 49 with seat 0 the chair;
// committee 2 holds every seventh seat, chaired by seat 7; committee 3 has no seats yet.
const P = (i: number) => `0190f0aa-0000-7000-8000-${String(i).padStart(12, "0")}`;
const seats: Seat[] = Array.from({ length: 435 }, (_, i) => ({
  key: `r${i}`,
  personId: P(i),
  name: `S${i}`,
  title: "Rep.",
  party: i % 2 ? "Republican" : "Democratic",
  district: String(i + 1),
  position: null,
  brokeWithParty: false,
  committeeKind: "policy",
  tenureYears: 1 + (i % 20),
  termYears: 2,
  unity: null,
  onCommittee: null,
  chair: false,
}));
const rows: CommitteeSeat[] = [
  ...Array.from({ length: 50 }, (_, i) => ({ committeeId: C(1), personId: P(i), chair: i === 0 })),
  ...Array.from({ length: 63 }, (_, k) => ({ committeeId: C(2), personId: P(k * 7), chair: k === 1 })),
];
const committees = [
  { id: C(1), name: "Agriculture" },
  { id: C(2), name: "Budget" },
  { id: C(3), name: "Ethics" },
];
const memberships = committeeIndex(seats, rows);
const modes = [
  { value: "party" as const, label: "Party", href: "/people?chart=us#makeup" },
  { value: "tenure" as const, label: "Tenure", href: "/people?chart=us&color=tenure#makeup" },
];

/** The chart as it renders at the current address; `served` is the committee the server drew. */
function chart(name: "committee" | "hl", served: string | null = null, hidden: [string, string][] = [["chart", "us"]]): string {
  const highlight: Highlight = { name, committees, memberships, picked: served, action: "/people", hidden };
  menu.last = null;
  return renderToStaticMarkup(
    <MakeupChart seats={seats} mode="party" modes={modes} label="House seats" highlight={highlight} empty={<p>none</p>} />,
  );
}

/** Each drawn seat's name and whether it is lit (not dimmed) and ringed. */
function drawn(html: string): Map<string, { lit: boolean; ringed: boolean }> {
  const out = new Map<string, { lit: boolean; ringed: boolean }>();
  for (const m of html.matchAll(/<circle data-seat=""[^>]*>/g)) {
    const tag = m[0];
    out.set(tag.match(/data-who="Rep\. ([^"]+)"/)![1]!, {
      lit: / opacity="1"/.test(tag),
      ringed: /stroke="var\(--ink\)"/.test(tag),
    });
  }
  return out;
}
/** The lit seats' names in seat order (the chart draws them in party order). */
const lit = (html: string) =>
  [...drawn(html)]
    .filter(([, s]) => s.lit)
    .map(([n]) => n)
    .sort((a, b) => Number(a.slice(1)) - Number(b.slice(1)));
const ringed = (html: string) => [...drawn(html)].filter(([, s]) => s.ringed).map(([n]) => n);
const line = (html: string) =>
  html
    .match(/<p class="note seat-note">([\s\S]*?)<\/p>/)![1]!
    .replace(/<[^>]+>/g, "")
    .trim();

/** A pick from the menu, as the reader makes it; the address then moves as Next.js keeps it in step. */
function pick(id: string) {
  if (!menu.last?.onChange) throw new Error("the committee menu has no in-place handler");
  menu.last.onChange(id);
}

const replaceState = vi.fn();
let fetchSpy: ReturnType<typeof vi.fn>;
const location = { href: `${BASE}/people?chart=us` };

function at(query: string) {
  address = new URLSearchParams(query);
  location.href = `${BASE}/people${query ? `?${query}` : ""}`;
}

beforeEach(() => {
  at("chart=us");
  replace.mockClear();
  push.mockClear();
  replaceState.mockReset();
  replaceState.mockImplementation((_state: unknown, _title: string, url: URL | string) => {
    const next = new URL(String(url), BASE);
    location.href = next.href;
    address = next.searchParams;
  });
  fetchSpy = vi.fn(() => Promise.reject(new Error("no request expected")));
  vi.stubGlobal("fetch", fetchSpy);
  vi.stubGlobal("window", { location, history: { state: { tree: 1 }, replaceState }, addEventListener: () => {}, removeEventListener: () => {} });
});
afterEach(() => vi.unstubAllGlobals());

describe("the highlight redraws in place", () => {
  it("lights the committee's seats, rings its chair, and updates the line, with no request for the chart", () => {
    const before = chart("hl");
    expect(lit(before)).toHaveLength(435);
    expect(ringed(before)).toEqual([]);
    // The line keeps its place with nothing picked (K-198).
    expect(line(before)).toBe("");

    pick(C(1));
    // The address follows with replaceState and no state of its own, so Next.js updates useSearchParams.
    expect(replaceState).toHaveBeenCalledTimes(1);
    expect(replaceState.mock.calls[0]![0]).toBeNull();
    expect(location.href).toBe(`${BASE}/people?chart=us&hl=${C(1)}`);
    const after = chart("hl");
    expect(lit(after)).toEqual(Array.from({ length: 50 }, (_, i) => `S${i}`));
    expect(ringed(after)).toEqual(["S0"]);
    expect(line(after)).toBe("Agriculture: 50 of 435 members highlighted; the chair is ringed.");
    expect(after).toContain(`<a href="/committees/${C(1)}">Agriculture</a>`);
    // The menu shows the pick.
    expect(menu.last!.picked).toBe(C(1));

    pick(C(2));
    const budget = chart("hl");
    expect(lit(budget)).toHaveLength(63);
    expect(ringed(budget)).toEqual(["S7"]);
    expect(line(budget)).toBe("Budget: 63 of 435 members highlighted; the chair is ringed.");

    // A committee with no seats this session dims every seat; None clears it from the address.
    pick(C(3));
    expect(lit(chart("hl"))).toEqual([]);
    expect(line(chart("hl"))).toBe("Ethics: 0 of 435 members highlighted; the chair is ringed.");
    pick("");
    expect(location.href).toBe(`${BASE}/people?chart=us`);
    expect(lit(chart("hl"))).toHaveLength(435);

    // The chart's own highlight asks the server for nothing: no fetch and no router request.
    expect(fetchSpy).not.toHaveBeenCalled();
    expect(replace).not.toHaveBeenCalled();
    expect(push).not.toHaveBeenCalled();
  });

  it("keeps the chart and the line the same size: one circle per seat and one line, picked or not", () => {
    const none = chart("hl");
    pick(C(2));
    const some = chart("hl");
    expect(drawn(some).size).toBe(drawn(none).size);
    expect(some.match(/class="note seat-note"/g)).toHaveLength(1);
    expect(none.match(/class="note seat-note"/g)).toHaveLength(1);
    // The seats keep their places: the same circles at the same points, only lit or dimmed.
    const points = (html: string) => [...html.matchAll(/<circle data-seat=""[^>]*? cx="([^"]+)" cy="([^"]+)"/g)].map((m) => `${m[1]},${m[2]}`);
    expect(points(some)).toEqual(points(none));
  });

  it("redraws a 435-seat House in well under 100 ms", () => {
    chart("hl");
    const times: number[] = [];
    for (const id of [C(1), C(2), C(1), C(2), C(1)]) {
      const t = performance.now();
      pick(id);
      chart("hl");
      times.push(performance.now() - t);
    }
    times.sort((a, b) => a - b);
    console.log(`k427: in-place redraw of 435 seats: median ${times[2]!.toFixed(1)} ms of ${times.map((x) => x.toFixed(1)).join(", ")}`);
    // The median of five: the pick, the address, and a full render of the chart and its 435 seats.
    expect(times[2]!).toBeLessThan(100);
  });

  it("shows what the address names on Back, Forward, and a reload", () => {
    at(`chart=us&hl=${C(2)}`);
    expect(lit(chart("hl", null))).toHaveLength(63);
    // The address, not the server's last pick, decides once the router has it.
    at("chart=us");
    expect(lit(chart("hl", C(2)))).toHaveLength(435);
    // An id that is not one of the chamber's committees highlights nothing.
    at(`chart=us&hl=${C(9)}`);
    expect(lit(chart("hl"))).toHaveLength(435);
    expect(committeeFromAddress(new URLSearchParams(`hl=${C(2)}`), "hl", committees, null)).toBe(C(2));
    expect(committeeFromAddress(new URLSearchParams(`committee=${C(1)},${C(2)}`), "committee", committees, null)).toBeNull();
    // Outside the router (no live address), the server's pick.
    expect(committeeFromAddress(null, "hl", committees, C(1))).toBe(C(1));
  });
});

describe("the list follows the list's own committee filter", () => {
  it("asks the router for the list once, after the redraw, with the page dropped", () => {
    at("chart=us&party=dem&page=3");
    chart("committee");
    pick(C(1));
    // The address already names the pick, back on page 1.
    expect(location.href).toBe(`${BASE}/people?chart=us&party=dem&committee=${C(1)}`);
    expect(replace).toHaveBeenCalledTimes(1);
    expect(replace).toHaveBeenCalledWith(`/people?chart=us&party=dem&committee=${C(1)}`, { scroll: false });
    // The chart drew from the page's own seats before the list came back.
    expect(lit(chart("committee"))).toHaveLength(50);
    expect(fetchSpy).not.toHaveBeenCalled();
    expect(push).not.toHaveBeenCalled();
  });

  it("two quick picks leave the second committee's list", () => {
    chart("committee");
    pick(C(1));
    // The second pick lands before the first list returns (the address is the first pick's).
    pick(C(2));
    expect(replace.mock.calls.map((c) => c[0])).toEqual([`/people?chart=us&committee=${C(1)}`, `/people?chart=us&committee=${C(2)}`]);
    // The router drops a pending navigation when a new one starts, so the last request is the list
    // that lands, and the address and the chart already name it.
    expect(location.href).toBe(`${BASE}/people?chart=us&committee=${C(2)}`);
    expect(lit(chart("committee"))).toHaveLength(63);
  });

  it("asks for no list with the chart's own hl", () => {
    chart("hl");
    pick(C(1));
    pick(C(2));
    expect(replace).not.toHaveBeenCalled();
  });
});

describe("with scripts off", () => {
  it("the GET form keeps its action, the menu's name, the other settings, and its submit button", () => {
    const html = chart("committee", C(1), [["chart", "us"], ["party", "dem"]]);
    const form = html.match(/<form[^>]*class="inline-form menu-form"[^>]*>[\s\S]*?<\/form>/)![0];
    expect(form).toContain('action="/people"');
    expect(form).toContain('data-scroll="false"');
    // Before the page's scripts run (and for good without them) the menu is a native select.
    expect(form).toMatch(/<select name="committee" aria-label="Highlight committee"/);
    expect(form).toContain('<input type="hidden" name="chart" value="us"/>');
    expect(form).toContain('<input type="hidden" name="party" value="dem"/>');
    expect(form).toMatch(/<noscript><button class="btn" type="submit">Show<\/button><\/noscript>/);
    // The server's pick is drawn: the address names it, as the page's own address does.
    at(`chart=us&committee=${C(1)}`);
    expect(lit(chart("committee", C(1)))).toHaveLength(50);
    const hl = chart("hl", null);
    expect(hl).toMatch(/<select name="hl" aria-label="Highlight committee"/);
  });
});

describe("highlightSeats", () => {
  it("lights the members and rings the chairs by seat index, and clears both with no committee", () => {
    const three = seats.slice(0, 3);
    const m = [{ id: C(1), seats: [0, 2], chairs: [2] }];
    expect(highlightSeats(three, m, C(1)).map((s) => [s.onCommittee, s.chair])).toEqual([
      [true, false],
      [false, false],
      [true, true],
    ]);
    expect(highlightSeats(three, m, null).map((s) => [s.onCommittee, s.chair])).toEqual([
      [null, false],
      [null, false],
      [null, false],
    ]);
  });
});

// ----- The server: one makeup entry per chamber, and a full render under a second ---------------

const t = tag();
// The test legislature's two-letter code, drawn from the j? family, which k380 draws from too (k730
// draws x?, k734 q?, k742 z?). A fixed code collided twice in CI: with k730's draw of "xy" (K-823),
// then with a second CI run's k427 on the shared database, whose insert of "jk" broke the unique
// index on (abbr, kind). The insert below takes the first j? code nobody holds (K-825).
let XY = "";
const JID = `ocd-jurisdiction/test:k427-${t}/government`;
const LOWER = `k427-${t}-lower`;
const ids: { session?: string; people: string[]; committees: string[] } = { people: [], committees: [] };

beforeAll(async () => {
  const c = await admin();
  try {
    const offset = Number.parseInt(t.slice(0, 2), 16) % 26;
    for (let i = 0; i < 26 && !XY; i++) {
      const code = `j${String.fromCharCode(97 + ((offset + i) % 26))}`;
      // Any kind holding the code would share the people page's chart key, so skip it too.
      if ((await c.query("select 1 from core.jurisdictions where abbr = $1", [code])).rowCount) continue;
      try {
        await c.query(
          `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
           values ($1, 'territory', $2, $3, 'America/New_York', 'Housland Legislature')`,
          [JID, `Housland ${t}`, code],
        );
        XY = code;
      } catch (error) {
        // Another run took the code between the check and the insert: try the next one.
        if ((error as { code?: string }).code !== "23505") throw error;
      }
    }
    if (!XY) throw new Error("No free two-letter test legislature code.");
    await c.query(
      `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats)
       values ($1, $2, 'lower', 'House of Representatives', 'Representative', 435)`,
      [LOWER, JID],
    );
    ids.session = (
      await c.query<{ id: string }>(
        `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
         values ($1, '2025-2026', '2025-2026 Legislature', 'biennium', true, '2025-01-06') returning id`,
        [JID],
      )
    ).rows[0]!.id;
    ids.people = (
      await c.query<{ id: string }>(
        `insert into core.people (full_name, sort_name)
         select 'Member ' || g || ' ${t}', 'member ' || lpad(g::text, 3, '0') from generate_series(1, 435) g returning id`,
      )
    ).rows.map((r) => r.id);
    await c.query(
      `insert into core.person_roles (person_id, chamber_id, party, start_date)
       select p, $2, case when n % 2 = 0 then 'Democratic' else 'Republican' end, '2025-01-06'
         from unnest($1::uuid[]) with ordinality as x(p, n)`,
      [ids.people, LOWER],
    );
    // Twenty committees of fifty, each chaired by its first member.
    ids.committees = (
      await c.query<{ id: string }>(
        `insert into core.committees (jurisdiction_id, chamber_id, name)
         select $1, $2, 'Committee ' || lpad(g::text, 2, '0') from generate_series(1, 20) g returning id`,
        [JID, LOWER],
      )
    ).rows.map((r) => r.id);
    await c.query(
      `insert into core.committee_members (committee_id, person_id, session_id, role)
       select k.id, ($2::uuid[])[1 + ((k.n * 37 + m * 11) % 435)], $3, case when m = 0 then 'chair' else 'member' end
         from unnest($1::uuid[]) with ordinality as k(id, n), generate_series(0, 49) m
       on conflict do nothing`,
      [ids.committees, ids.people, ids.session],
    );
  } finally {
    await c.end();
  }
});

afterAll(async () => {
  const c = await admin();
  try {
    await c.query("delete from core.committee_members where committee_id = any($1::uuid[])", [ids.committees]);
    await c.query("delete from core.committees where jurisdiction_id = $1", [JID]);
    await c.query("delete from core.person_roles where chamber_id = $1", [LOWER]);
    await c.query("delete from core.people where id = any($1::uuid[])", [ids.people]);
    await c.query("delete from core.sessions where jurisdiction_id = $1", [JID]);
    await c.query("delete from core.chambers where jurisdiction_id = $1", [JID]);
    await c.query("delete from core.jurisdictions where id = $1", [JID]);
  } finally {
    await c.end();
  }
});

describe("the server's makeup read", () => {
  it("reads every committee's seats with the chamber, so any pick draws from one entry", async () => {
    const { withPublic } = await import("@/lib/data/public");
    const { chamberMakeup } = await import("@/lib/data/votePage");
    const m = (await withPublic((client) => chamberMakeup({ client }, LOWER, null, { unity: false, inPlace: true })))!;
    expect(m.seats).toHaveLength(435);
    expect(m.committees).toHaveLength(20);
    expect(m.memberships).toHaveLength(20);
    // The in-place highlight matches the server's own per-seat highlight for the same committee.
    const one = ids.committees[3]!;
    const server = (await withPublic((client) => chamberMakeup({ client }, LOWER, one, { unity: false })))!;
    const byKey = new Map(highlightSeats(m.seats, m.memberships, one).map((s) => [s.key, [s.onCommittee, s.chair]]));
    for (const s of server.seats) expect(byKey.get(s.key), s.name).toEqual([s.onCommittee, s.chair]);
    // The added data, sent once with the chart: a few digits a seat (decision 0485 has the U.S. House).
    const bytes = JSON.stringify(m.memberships).length;
    console.log(`k427: memberships for 20 committees of 50 in a 435-seat House: ${bytes} bytes`);
    expect(bytes).toBeLessThan(8_000);
    // The people page's makeup has no map to draw, so it reads none.
    expect(m.tiles).toEqual([]);
  });

  it("keys the entry by chamber only, with no committee", async () => {
    const page = (await import("node:fs")).readFileSync(new URL("../lib/data/pageLoads.ts", import.meta.url), "utf8");
    expect(page).toContain('sharedRead(["makeup-2", abbr, side]');
    const people = (await import("node:fs")).readFileSync(new URL("../app/(public)/people/(index)/page.tsx", import.meta.url), "utf8");
    expect(people).toContain("await loadMakeup(target.leg.abbr, target.side)");
    expect(people).toContain("highlight={highlight}");
    // The list's committee filter still filters the list when the chart's pick is the list's key.
    expect(people).toContain('committeeKey={chartApart ? "hl" : "committee"}');
  });

  it("renders /people?chart=<code>&committee=<id> with the highlight, well under a second", async () => {
    const { default: PeoplePage } = await import("@/app/(public)/people/(index)/page");
    const id = ids.committees[0]!;
    at(`chart=${XY}&committee=${id}`);
    const render = async () => {
      const t0 = performance.now();
      const html = renderToStaticMarkup((await PeoplePage({ searchParams: Promise.resolve({ chart: XY, committee: id }) })) as React.ReactElement);
      return { html, ms: performance.now() - t0 };
    };
    await render();
    const runs = [await render(), await render(), await render()];
    const ms = runs.map((r) => r.ms).sort((a, b) => a - b);
    console.log(`k427: full server render of /people?chart=${XY}&committee=<id>: ${ms.map((x) => x.toFixed(0)).join(", ")} ms`);
    expect(ms[1]!).toBeLessThan(1000);
    const html = runs[0]!.html;
    expect(html).toMatch(/Committee 01<\/a>: 50 of 435 members highlighted; the chair is ringed\./);
    expect(lit(html)).toHaveLength(50);
    // The list filters by the committee: its fifty members, on page 1.
    expect(html).toMatch(/Members 1 to 50 of 50/);
  });
});
