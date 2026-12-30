// K-450 (decision 0506): the hearings page's Upcoming and Past views and the bill list's filters.
// The page is rendered with its shared reads mocked (as in k381-vote-hearing-pages.test.tsx), and
// the filter helpers are checked on their own.
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("notFound");
  },
  useRouter: () => ({ push: () => {}, replace: () => {}, refresh: () => {} }),
  usePathname: () => "/hearings",
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/lib/data/reps", async (orig) => ({ ...(await orig<object>()), readDistrictCookie: async () => null }));
const fixture = vi.hoisted(() => ({ hearings: null as unknown, keys: [] as unknown[][], direct: 0, totals: { hearings: 5, legislatures: 1, since: "2024-04-10" } }));
vi.mock("@/lib/cache", async (orig) => ({
  ...(await orig<object>()),
  sharedRead: async (key: unknown[]) => {
    fixture.keys.push(key);
    return key[0] === "legislature-codes"
      ? ["oh", "us"]
      : key[0] === "hearing-totals"
        ? fixture.totals
      : key[0] === "jurisdiction"
        ? ((fixture.hearings as { state?: unknown } | null)?.state ?? null)
        : fixture.hearings;
  },
}));
// Search words skip the shared cache and read the database directly, as on the bill list.
vi.mock("@/lib/data/public", async (orig) => ({
  ...(await orig<object>()),
  withPublic: async () => {
    fixture.direct += 1;
    return fixture.hearings;
  },
}));

import HearingsPage from "@/app/(public)/hearings/page";
import type { HearingRow } from "@/lib/data/public";
import { hearingHref, hearingsHref, NO_HEARING_FILTERS, parseHearingFilters } from "@/lib/hearing-filters";

const COMMITTEE = "01900000-0000-7000-8000-0000000c0001";

function hearing(n: number, over: Partial<HearingRow> = {}): HearingRow {
  return {
    id: `01900000-0000-7000-8000-00000000${String(n).padStart(4, "0")}`,
    sourceKey: `k${n}`,
    day: "2026-11-20",
    time: "9:00 AM EST",
    startsAt: new Date("2026-11-20T14:00:00Z"),
    timeZone: "America/New_York",
    committeeId: COMMITTEE,
    committeeName: "Health",
    chamberName: "Senate",
    location: "Room 1",
    status: "held",
    agendaUrl: null,
    abbr: "oh",
    items: [
      { billId: "b1", identifier: "HB 582", path: "/bills/oh/136/hb-582", title: "Regards embalmers", kind: "public_hearing", description: null, baseNumber: 582, session: "136" },
    ],
    adapter: "oh",
    asOf: new Date("2026-12-02T12:00:00Z"),
    ...over,
  };
}

const ohio = { id: "ocd-jurisdiction/country:us/state:oh/government", abbr: "oh", name: "Ohio", legislatureName: "Ohio General Assembly", timezone: "America/New_York" };

// 51 separate meetings, an hour apart: identical rows would show once (K-927).
const fiftyOne = () => Array.from({ length: 51 }, (_, i) => hearing(i + 1, { startsAt: new Date(Date.UTC(2026, 10, 20, 14 - i)) }));

function data(hearings: HearingRow[], pastTotal: number = hearings.length) {
  return {
    state: ohio,
    hearings,
    pastTotal,
    links: [{ kind: "testimony_signup", urlPattern: "https://oh.example.gov/testify/{hearing}" }],
    states: [
      { ...ohio, kind: "state" },
      { id: "us", abbr: "us", name: "United States", legislatureName: "Congress", timezone: "America/New_York", kind: "federal" },
    ],
    today: "2026-12-02",
    from: null,
    to: null,
    read: null,
    menus: {
      chambers: [
        { kind: "lower", name: "House" },
        { kind: "upper", name: "Senate" },
      ],
      committees: [{ id: COMMITTEE, name: "Health", chamberName: "Senate" }],
    },
  };
}

async function page(sp: Record<string, string>): Promise<string> {
  const el = await (HearingsPage as unknown as (p: unknown) => Promise<React.ReactElement>)({ searchParams: Promise.resolve(sp) });
  return renderToStaticMarkup(el);
}

const headings = (html: string) =>
  [...html.matchAll(/<h([1-6])[^>]*>([\s\S]*?)<\/h\1>/g)].map((m) => `h${m[1]} ${m[2]!.replace(/<[^>]+>/g, "").trim()}`);

beforeEach(() => {
  fixture.keys = [];
  fixture.direct = 0;
});

describe("the Past view", () => {
  it("lists the hearings newest first under their days, with no testimony column", async () => {
    fixture.hearings = data([
      hearing(1, { day: "2026-11-30", startsAt: new Date("2026-11-30T15:00:00Z") }),
      hearing(2, { day: "2026-11-20", status: "cancelled" }),
      hearing(3, { day: "2026-11-20", status: "scheduled", items: [] }),
    ]);
    const html = await page({ state: "oh", view: "past" });
    expect(headings(html)).toEqual(["h1 Hearings in Ohio", "h2 Monday, Nov 30, 2026", "h2 Friday, Nov 20, 2026"]);
    expect(html).toContain('<div class="hearings-page no-testify">');
    expect(html).not.toContain("Sign up to testify");
    expect(html).not.toContain("testimony sign-up link");
    // The stored status, never a guessed one: a past hearing still marked scheduled says nothing.
    expect(html).toContain('<div class="note">Held</div>');
    expect(html).toContain('<div class="result-bad">Cancelled</div>');
    expect(html).toContain("No agenda available.");
    expect(html).toContain('<p id="hearing-list-summary" class="list-summary" aria-live="polite">3 past hearings.</p>');
  });

  it("links every bill on an agenda to its page, and anchors each hearing's row", async () => {
    fixture.hearings = data([hearing(1)]);
    const html = await page({ state: "oh", view: "past" });
    expect(html).toContain('<a class="bill-no" href="/bills/oh/136/hb-582">HB 582</a>');
    expect(html).toContain(`<td role="cell" class="col-time" id="hearing-${hearing(1).id}">`);
    expect(html).toContain(`<a class="person-link" href="/committees/${COMMITTEE}">Health</a>`);
  });

  it("pages back 50 at a time with Earlier hearings, keeping the filters", async () => {
    // 51 rows read, 50 shown; the line says the exact total of every page, 1,204 (K-625).
    fixture.hearings = data(fiftyOne(), 1204);
    const html = await page({ state: "oh", view: "past", status: "held" });
    expect(html.match(/<tr role="row">/g)!.length).toBe(1 + 50);
    expect(html).toContain(`href="/hearings?state=oh&amp;view=past&amp;status=held&amp;after=${hearing(50).id}"`);
    expect(html).toContain(">Earlier hearings<");
    expect(html).toContain("1,204 past hearings, held.");
    expect(html).not.toContain("or more");
    const later = await page({ state: "oh", view: "past", after: hearing(50).id });
    expect(later).toContain(">Newest hearings<");
    expect(fixture.keys.some((k) => k[0] === "hearings" && k.includes(hearing(50).id))).toBe(true);
  });

  it("leaves the number out, never guesses, when the count ran out of time (K-625)", async () => {
    fixture.hearings = { ...data(fiftyOne()), pastTotal: null };
    const html = await page({ state: "oh", view: "past", status: "held" });
    expect(html).toContain('aria-live="polite">Past hearings, held.</p>');
    expect(html).not.toMatch(/\b50 past hearings|or more/);
  });

  it("says so when nothing matches", async () => {
    fixture.hearings = data([]);
    expect(await page({ state: "oh", view: "past" })).toContain("No past hearings recorded.");
    expect(await page({ state: "oh", view: "past", agenda: "bill" })).toContain("No hearings match these filters.");
  });
});

describe("the Upcoming view", () => {
  it("is the page it was, under one title (K-619): next 7 days, sign-up buttons, and the week pager", async () => {
    fixture.hearings = data([hearing(1, { day: "2026-12-03", status: "scheduled" })]);
    const html = await page({ state: "oh" });
    expect(html).toContain("<h1>Hearings in Ohio</h1>");
    expect(html).toContain('<p class="k-lede">5 hearings in Ohio since April 2024.</p>');
    expect(html).toContain("1 hearing in the next 7 days.");
    expect(html).toContain('<div class="hearings-page">');
    expect(html).toContain("Sign up to testify");
    // K-927: the first week's previous button is a disabled "Earlier week"; Past is the switch's job.
    expect(html).toContain('<span class="btn small" aria-disabled="true">Earlier week</span>');
    expect(html).not.toContain(">Past hearings<");
    expect(html).toContain(">Past</a>");
    expect(html).toContain(">Next week<");
    expect(fixture.keys).toContainEqual(["hearings", "oh", null]);
  });

  it("defaults to all jurisdictions when no state is given, with an intuitive link to past hearings", async () => {
    fixture.hearings = { ...data([hearing(1, { day: "2026-12-03", status: "scheduled" })]), state: null };
    const html = await page({});
    expect(html).toContain("<h1>Hearings</h1>");
    expect(html).toContain("All times are in each legislature&#x27;s local time.");
    expect(html).toContain("All legislatures");
    expect(html).toContain("Ohio · Senate · Room 1");
    expect(html).toContain(">Past</a>");
    expect(fixture.keys).toContainEqual(["hearings", "all", null]);

    fixture.hearings = { ...data([]), state: null };
    const emptyHtml = await page({});
    expect(emptyHtml).toContain("See past hearings");
    expect(emptyHtml).toContain('href="/hearings?view=past"');
  });
});

describe("the filters", () => {
  it("offer the bill list's controls: search, When, chamber, committee, status, agenda, and dates", async () => {
    fixture.hearings = data([hearing(1)]);
    const html = await page({ state: "oh", view: "past" });
    expect(html).toContain('<div class="bill-browse hearing-browse">');
    expect(html).toContain('role="search" aria-label="Filter hearings"');
    expect(html).toContain('placeholder="Committee or bill number"');
    expect(html).toMatch(/<nav class="seg" aria-label="When">/);
    expect(html).toContain('href="/hearings?state=oh">Upcoming</a>');
    expect(html).toContain('<a aria-current="page" data-keep-scroll="" data-toggle="" href="/hearings?state=oh&amp;view=past">Past</a>');
    expect(html).toMatch(/<nav class="seg" aria-label="Chamber">/);
    expect(html).toMatch(/<nav class="seg" aria-label="Bills on the agenda">/);
    for (const label of ["Committee", "Status", "Dates from"]) expect(html).toContain(`>${label}</`);
    expect(html).toContain('<section class="list-panel" aria-labelledby="hearing-list-summary">');
    // The legislature switch keeps the view.
    expect(html).toMatch(/data-legislature-switch=""[^>]*><span class="label-inline">Legislature<\/span><input type="hidden" name="view" value="past"\/>/);
  });

  it("names the filters in the line over the list, with a link to clear them", async () => {
    fixture.hearings = data([hearing(1)]);
    const html = await page({ state: "oh", view: "past", committee: COMMITTEE, status: "held,cancelled", agenda: "bill", from: "2026-11-01", to: "2026-11-30" });
    expect(html).toContain("1 past hearing of Health, Nov 1, 2026 to Nov 30, 2026, held or cancelled, with a bill on the agenda.");
    expect(html).toContain('href="/hearings?state=oh&amp;view=past">Clear filters</a>');
  });

  it("send search words to the database, not the shared cache", async () => {
    fixture.hearings = data([hearing(1)]);
    const html = await page({ state: "oh", view: "past", q: "embalmers" });
    expect(fixture.direct).toBe(1);
    expect(fixture.keys.some((k) => k[0] === "hearings")).toBe(false);
    expect(html).toContain("1 past hearing, matching &quot;embalmers&quot;.");
  });

  it("read a date range on the upcoming list with no week pager", async () => {
    fixture.hearings = { ...data([hearing(1, { status: "scheduled" })]), from: null, to: "2026-12-20" };
    const html = await page({ state: "oh", to: "2026-12-20" });
    expect(html).toContain("<h1>Hearings in Ohio</h1>");
    expect(html).toContain("Dec 2, 2026 to Dec 20, 2026");
    expect(html).not.toContain(">Next week<");
  });
});

describe("the filter helpers", () => {
  it("read the address and drop what they do not know", () => {
    const { filters, errors } = parseHearingFilters({
      view: "past",
      chamber: "upper",
      committee: COMMITTEE.toUpperCase(),
      status: "held,bogus,held",
      agenda: "bill",
      q: "  water   rights ",
      from: "2026-11-30",
      to: "2026-11-01",
    });
    expect(filters).toEqual({
      view: "past",
      chamber: "upper",
      committee: COMMITTEE,
      statuses: ["held"],
      withBill: true,
      q: "water rights",
      from: "2026-11-01",
      to: "2026-11-30",
    });
    expect(errors).toEqual([]);
    expect(parseHearingFilters({ committee: "x';drop", chamber: "joint", from: "2026-13-45" }).filters).toMatchObject({
      view: "upcoming",
      committee: null,
      chamber: null,
      from: null,
    });
    expect(parseHearingFilters({ from: "soon" }).errors).toEqual(["The first date is not a date. Use YYYY-MM-DD."]);
  });

  it("build addresses: a change of view drops the dates, a change of legislature drops the committee", () => {
    const f = { ...NO_HEARING_FILTERS, view: "past" as const, from: "2026-11-01", committee: COMMITTEE };
    expect(hearingsHref("oh", f, { view: null })).toBe(`/hearings?state=oh&committee=${COMMITTEE}`);
    expect(hearingsHref("oh", f, { state: "wa" })).toBe("/hearings?state=wa&view=past&from=2026-11-01");
    expect(hearingsHref("oh", f, { status: ["held", "cancelled"] })).toBe(
      `/hearings?state=oh&view=past&committee=${COMMITTEE}&status=held,cancelled&from=2026-11-01`,
    );
  });

  it("link one hearing to its row on the right list", () => {
    const h = { id: "h1", abbr: "oh", day: "2026-11-20", committeeId: COMMITTEE };
    expect(hearingHref(h, true)).toBe(`/hearings?state=oh&view=past&committee=${COMMITTEE}&from=2026-11-20&to=2026-11-20#hearing-h1`);
    expect(hearingHref({ ...h, committeeId: null }, false)).toBe("/hearings?state=oh&from=2026-11-20&to=2026-11-20#hearing-h1");
  });
});
