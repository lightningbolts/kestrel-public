// K-609 (decision 0636): a detail page is one stack of sections that alternates paper and white.
// This renders each page from stand-in data and checks that its body is a `.bands` stack whose
// direct children are only sections (or a column that holds a section and its aside), and that the
// stylesheet paints every other child white without a clip path or a white card on white.
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeAll, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("notFound");
  },
  permanentRedirect: () => {
    throw new Error("redirect");
  },
  useRouter: () => ({ push: () => {}, replace: () => {}, refresh: () => {} }),
  usePathname: () => "/",
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("next/headers", () => ({ cookies: async () => ({ get: () => undefined }) }));
vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => null }));
vi.mock("@/lib/data/reps", async (orig) => ({ ...(await orig<object>()), readDistrictCookie: async () => null }));
vi.mock("@/lib/data/statuteOverlay", async (orig) => ({
  ...(await orig<object>()),
  lawWorkspace: async () => null,
}));
vi.mock("@/lib/data/known", async (orig) => ({ ...(await orig<object>()), knownLegislature: async () => "ga" }));
vi.mock("@/lib/data/compare", async (orig) => ({ ...(await orig<object>()), loadPolicySpread: async () => [] }));
vi.mock("@/lib/data/voteRecord", async (orig) => ({
  ...(await orig<object>()),
  voteRecord: async () => ({
    sessions: [],
    session: null,
    stats: { total: 0, voted: 0, aye: 0, nay: 0, missed: 0, broke: 0 },
    counts: { all: 0, voted: 0, aye: 0, nay: 0, nv: 0, broke: 0 },
    rows: [],
    more: false,
    older: null,
    sources: [],
  }),
}));

const f = vi.hoisted(() => ({
  bill: null as unknown,
  billVersions: null as unknown,
  vote: null as unknown,
  person: null as unknown,
  committee: null as unknown,
  order: null as unknown,
  lawState: null as unknown,
  lawCite: null as unknown,
}));

vi.mock("@/lib/data/pageLoads", async (orig) => ({
  ...(await orig<object>()),
  loadBill: async () => f.bill,
  loadBillVersions: async () => f.billVersions,
  loadBillStatutes: async () => [],
  loadMemberCasts: async () => [],
  loadVotePage: async (id: string) => (id === VOTE ? f.vote : null),
  loadBillFiscal: async () => ({ packages: [], read: null }),
  loadBillSignIns: async () => ({ hearings: [], read: null }),
  loadBillGraph: async () => null,
  loadPolicySpread: async () => [],
  loadBillMachineText: async () => ({ lengths: [], detail: null, related: [] }),
  loadPerson: async () => f.person,
  loadPersonSurvivor: async () => null,
  loadCommittee: async () => f.committee,
}));

// Both law pages' reads (K-1052).
vi.mock("@/lib/data/lawPages", () => ({
  loadLawRoot: async () => f.lawState,
  loadLawPart: async () => f.lawCite,
  loadLawNode: async () => null,
}));

vi.mock("@/lib/cache", async (orig) => ({
  ...(await orig<object>()),
  sharedRead: async (key: unknown[], fn?: (client: unknown) => unknown) => {
    const head = key[0];
    if (head === "executive-order") return f.order;
    if (head === "legislature-read") return null;
    if (head === "bill-classification") return ["bill"];
    return fn ? fn({}) : null;
  },
}));

import BillPage from "@/app/(public)/bills/[state]/[session]/[id]/page";
import VotePage from "@/app/(public)/votes/[id]/page";
import PersonPage from "@/app/(public)/people/[id]/page";
import CommitteePage from "@/app/(public)/committees/[id]/page";
import OrderPage from "@/app/(public)/executive-orders/[state]/[number]/page";
import LawStatePage from "@/app/(public)/law/[state]/page";
import LawCitePage from "@/app/(public)/law/[state]/[cite]/page";
import { PageSkeleton } from "@/components/PageSkeleton";
import { codeFor } from "@/lib/data/statutes";
import type { SkeletonShape } from "@/lib/page-loading";
import { siteCss } from "./k377-css";

const VOTE = "01900000-0000-7000-8000-00000000d001";
const PERSON = "01900000-0000-7000-8000-000000000115";
const COMMITTEE = "01900000-0000-7000-8000-00000000e001";
const BILL = "01900000-0000-7000-8000-0000000000b1";

beforeAll(() => {
  const asOf = new Date("2026-12-01T12:00:00Z");
  const seat = {
    key: "s1",
    personId: null,
    name: "A. Member",
    title: "Rep.",
    party: "Democratic",
    district: "1",
    position: "aye",
    brokeWithParty: false,
    committeeKind: "policy",
    tenureYears: 2,
    termYears: 2,
    unity: null,
    onCommittee: true,
    chair: true,
  };
  const bill = {
    id: BILL,
    abbr: "wa",
    jurisdictionName: "Washington",
    sessionName: "2025-2026 Regular Session",
    identifier: "HB 1000",
    shortTitle: "A ferry bill",
    title: "Concerning ferry fares",
    description: "Sets the fares on state ferries.",
    stage: "in_committee",
    lastLive: null,
    introducedOn: "2025-01-14",
    lastActionOn: "2025-02-01",
    originChamberId: "c1",
    timeZone: "America/Los_Angeles",
    adapter: "wa",
    asOf,
  };
  f.bill = {
    bill,
    actions: [],
    stages: [],
    chambers: [{ id: "c1", name: "House" }],
    votes: { votes: [], counts: [] },
    sponsors: [],
    hearings: [],
    pastHearings: [],
    links: [],
    key: { session: "2025-2026", baseNumber: 1000, sessionEnded: false },
    members: [],
    currentSessionIdentifier: "2025-2026",
    lastRead: null,
  };
  f.billVersions = {
    versions: [{ id: "v1", label: "Original bill", versionDate: "2025-01-14", url: "https://example.test/v1", pageCount: null, hasText: false, readAt: null }],
    summaries: [],
  };
  const head = {
    id: VOTE,
    chamberId: "c1",
    chamberName: "House",
    chamberSeats: 7,
    committeeName: null,
    votedOn: "2026-12-01",
    motion: "On the motion to concur in Senate amendments",
    motionKind: "passage",
    threshold: "majority_elected",
    recordKind: "roll_call",
    result: "pass",
    reportedCounts: { aye: 3, nay: 2 },
    countsMatch: true,
    adapter: "wa",
    asOf,
    billId: BILL,
    billIdentifier: "HB 1000",
    committeeId: null,
    sessionId: "s1",
    memberTitle: "Representative",
    termYears: 2,
    needed: 4,
    casts: 5,
    aye: 3,
    nay: 2,
    notVoting: 0,
    timeZone: "America/Los_Angeles",
    abbr: "wa",
    sessionName: "2025-2026 Regular Session",
    billLabel: "HB 1000",
    billTitle: "A ferry bill",
    billPath: "/bills/wa/2025-2026/hb-1000",
  };
  f.vote = {
    vote: {
      abbr: "wa",
      sessionName: head.sessionName,
      motion: head.motion,
      billIdentifier: head.billLabel,
      billTitle: head.billTitle,
      billPath: head.billPath,
    },
    head,
    seats: [
      { ...seat, key: "s1", name: "Member 1", fullName: "Member 1", party: "Democratic", district: "1", position: "aye" },
      { ...seat, key: "s2", name: "Member 2", fullName: "Member 2", party: "Republican", district: "2", position: "nay" },
    ],
    tiles: [],
    shapeMap: null,
    split: [],
    changed: { rollCalls: [], members: [] },
    others: [
      { id: "v2", votedOn: "2026-11-19", motion: "Passed as amended", chamberName: "Senate", aye: 23, nay: 9, recordKind: "roll_call" },
    ],
    committees: [],
    memberships: [],
  };
  f.person = {
    m: {
      personId: PERSON,
      name: "Nora Banks",
      party: "D",
      chamberId: "c1",
      chamberName: "House",
      jurisdictionId: "j1",
      memberTitle: "Representative",
      kind: "lower",
      district: "15",
      seatLabel: null,
      title: null,
      imageUrl: null,
      contact: {},
      links: [],
      since: "2025-01-06",
      adapter: "wa",
      asOf,
      timeZone: "America/Los_Angeles",
      jurisdictionName: "Washington",
      jurisdictionAbbr: "wa",
      jurisdictionKind: "state",
    },
    committees: [],
    bills: [],
    moreBills: false,
    billTotal: 0,
    scores: null,
    billSources: [],
    committeeSources: [],
    lastRead: null,
    sponsorsMissing: false,
  };
  f.committee = {
    committee: {
      id: COMMITTEE,
      name: "Transportation",
      chamberId: "c1",
      chamberName: "House",
      parentId: null,
      parentName: null,
      active: true,
      sessionName: "2025-2026 Regular Session",
      members: [],
      abbr: "wa",
      jurisdictionName: "Washington",
      adapter: "wa",
      asOf,
      timeZone: "America/Los_Angeles",
    },
    hearings: [],
    recent: [],
    makeup: {
      seats: [seat],
      head: { name: "House", adapter: "wa", asOf },
      count: { seats: 2, filled: 1, vacant: 1, needed: 2, delegates: 0 },
      delegates: [],
    },
  };
  f.order = {
    kind: "state",
    number: "12.04.26.04",
    title: "An order about ferries",
    status: "active",
    sourceStatus: null,
    signedOn: "2026-12-04",
    publishedOn: null,
    citation: null,
    issuedBy: "The Governor",
    sourceUrl: "https://example.test/order",
    notes: null,
    textUrl: "https://example.test/order.txt",
    adapter: "ga",
    textFetchedAt: asOf,
    timezone: "America/New_York",
    abbr: "ga",
    jurisdictionName: "Georgia",
  };
  const session = { id: "s1", identifier: "2025-2026", name: "2025-2026 Regular Session" };
  const child = {
    cite: "RCW 48.01.010",
    level: "title",
    parentCite: null,
    heading: "Utilities",
    officialUrl: "https://example.test/law",
    removed: false,
    depth: 0,
    sectionCount: 5,
    children: 0,
    bills: 25,
    activityAt: null,
  };
  const read = { adapter: "wa", asOf };
  f.lawState = {
    code: codeFor("wa")!,
    session,
    sessions: [session],
    sessionId: session.id,
    children: [child],
    activityAt: asOf,
    subtree: { rows: [], capped: false },
    edges: [],
    bills: { rows: [], total: 0 },
    read,
  };
  const node = { ...child, cite: "RCW 48.01.010", level: "section", heading: "Utilities", sectionCount: 0 };
  f.lawCite = {
    code: codeFor("wa")!,
    path: [node],
    node,
    children: [],
    text: {
      current: {
        title: null,
        body: "The commission regulates utilities.",
        history: null,
        notes: null,
        asOf: "2026-12-01",
        url: "https://example.test/section",
        firstSeenAt: asOf,
      },
      earlier: [],
    },
    allBills: { rows: [], total: 0 },
    currentBills: { rows: [], total: 0 },
    activityAt: null,
    subtree: { rows: [], capped: false },
    edges: [],
    cites: [],
    citedBy: { rows: [], total: 0 },
    session,
    sessions: [session],
    sessionId: session.id,
    read,
  };
});

async function render(page: unknown, props: unknown): Promise<string> {
  const el = await (page as (p: unknown) => Promise<React.ReactElement>)(props);
  return renderToStaticMarkup(el);
}

/** The direct element children of the first element whose class list has `className`. */
function bandChildren(html: string, className = "bands"): { tag: string; cls: string }[] {
  const at = html.search(new RegExp(`<([a-z0-9]+)[^>]*class="[^"]*\\b${className}\\b[^"]*"[^>]*>`));
  expect(at, `${className} element`).toBeGreaterThan(-1);
  const open = html.indexOf(">", at) + 1;
  const out: { tag: string; cls: string }[] = [];
  let depth = 0;
  const re = /<(\/?)([a-z0-9]+)([^>]*)>/gi;
  re.lastIndex = open;
  for (let m = re.exec(html); m; m = re.exec(html)) {
    const [, close, tag, attrs] = m;
    if (close) {
      if (depth === 0) break;
      depth -= 1;
      continue;
    }
    if (depth === 0) {
      const cls = /class="([^"]*)"/.exec(attrs ?? "")?.[1] ?? "";
      out.push({ tag: tag!.toLowerCase(), cls });
      if (!/\/$/.test(attrs ?? "") && !/^(input|img|br|hr|meta|link)$/.test(tag!.toLowerCase())) depth += 1;
    } else if (!/\/$/.test(attrs ?? "") && !/^(input|img|br|hr|meta|link)$/.test(tag!.toLowerCase())) {
      depth += 1;
    }
  }
  return out;
}

const aside = (c: { tag: string; cls: string }) => c.tag === "div" && /\baside-layout\b/.test(c.cls);
const onlySections = (children: { tag: string; cls: string }[]) =>
  children.every((c) => c.tag === "section" || aside(c));

describe("detail pages stack their sections on alternating bands", () => {
  it("the bill page", async () => {
    const html = await render(BillPage, {
      params: Promise.resolve({ state: "wa", session: "2025-2026", id: "hb-1000" }),
      searchParams: Promise.resolve({}),
    });
    const children = bandChildren(html);
    expect(children).toHaveLength(7);
    expect(onlySections(children)).toBe(true);
    expect(children.filter(aside)).toHaveLength(2);
    expect(children.filter((c) => c.tag === "section" && /\bband-main\b/.test(c.cls))).toHaveLength(4);
  });

  it("the vote page", async () => {
    const html = await render(VotePage, { params: Promise.resolve({ id: VOTE }), searchParams: Promise.resolve({}) });
    const children = bandChildren(html);
    // K-727 puts Ask AI inside the result section, so the existing bands keep their colours.
    expect(children).toHaveLength(5);
    expect(onlySections(children)).toBe(true);
    expect(children[0]!.cls).toContain("vote-result");
    expect(html.slice(html.indexOf('class="vote-result"'), html.indexOf('id="seats"'))).toContain('id="ask-ai"');
  });

  it("the person page", async () => {
    const html = await render(PersonPage, { params: Promise.resolve({ id: PERSON }), searchParams: Promise.resolve({}) });
    const children = bandChildren(html);
    // K-727 puts Ask AI inside the profile's overview band, so the two bands do not flip.
    expect(children).toHaveLength(2);
    expect(onlySections(children)).toBe(true);
    expect(aside(children[0]!)).toBe(true);
    expect(children[1]!.cls).toContain("band-main");
    expect(html.slice(html.indexOf('class="aside-layout pp-cols"'), html.indexOf('class="section pp-sub band-main"'))).toContain('id="ask-ai"');
  });

  it("the committee page", async () => {
    const html = await render(CommitteePage, { params: Promise.resolve({ id: COMMITTEE }) });
    const children = bandChildren(html);
    // K-727 puts Ask AI inside the committee's overview band, so the two bands do not flip.
    expect(children).toHaveLength(2);
    expect(onlySections(children)).toBe(true);
    expect(aside(children[0]!)).toBe(true);
    expect(children[1]!.cls).toContain("band-main");
    expect(html.slice(html.indexOf('class="aside-layout pp-cols"'), html.indexOf('class="pp-sub band-main"'))).toContain('id="ask-ai"');
  });

  it("the executive order page", async () => {
    const html = await render(OrderPage, { params: Promise.resolve({ state: "ga", number: "12.04.26.04" }) });
    const children = bandChildren(html);
    expect(children).toHaveLength(2);
    expect(onlySections(children)).toBe(true);
    // The source line belongs to the first section, not to the stack.
    expect(html.indexOf('class="source"')).toBeLessThan(html.indexOf("<h2 id=\"eo-text\">"));
  });

  it("the law state page", async () => {
    const html = await render(LawStatePage, { params: Promise.resolve({ state: "wa" }), searchParams: Promise.resolve({}) });
    const children = bandChildren(html);
    expect(children).toHaveLength(3);
    expect(onlySections(children)).toBe(true);
  });

  it("the law title page", async () => {
    const html = await render(LawCitePage, {
      params: Promise.resolve({ state: "wa", cite: "RCW-48" }),
      searchParams: Promise.resolve({}),
    });
    const children = bandChildren(html);
    expect(children).toHaveLength(5);
    expect(onlySections(children)).toBe(true);
  });
});

describe("the loading skeletons match the band stacks", () => {
  const counts: Partial<Record<SkeletonShape, number>> = { bill: 6, vote: 5, person: 2, committee: 2, order: 2, law: 3 };
  it.each(Object.entries(counts))("%s: the skeleton has the page's band count", (shape, count) => {
    const html = renderToStaticMarkup(<PageSkeleton shape={shape as SkeletonShape} />);
    const children = bandChildren(html);
    expect(children).toHaveLength(count!);
    expect(onlySections(children)).toBe(true);
  });
});

describe("the band stylesheet", () => {
  const css = siteCss().replace(/\/\*[\s\S]*?\*\//g, "");
  const bandRules = [...css.matchAll(/([^{}]+)\{([^}]*)\}/g)]
    .filter((m) => /\bbands\b/.test(m[1]!))
    .map((m) => ({ sel: m[1]!.trim(), body: m[2]! }));

  it("paints every even child with the raised border image", () => {
    const even = bandRules.find((r) => r.sel === ".bands > :nth-child(even)");
    expect(even).toBeTruthy();
    expect(even!.body).toContain("background: var(--raised)");
    expect(even!.body).toContain("border-image: linear-gradient(var(--raised) 0 0) fill 0 / 0 / 0 100vmax");
  });

  it("spaces each child by the section gap, with no clip path", () => {
    const all = bandRules.find((r) => r.sel === ".bands > *");
    expect(all!.body).toContain("padding: var(--section-gap) 0");
    expect(bandRules.find((r) => r.sel === ".bands > :first-child")!.body).toContain("padding-top: 40px");
    for (const rule of bandRules) expect(rule.body, rule.sel).not.toContain("clip-path");
  });

  it("takes the white fill off cards inside a white child", () => {
    const cards = bandRules.find((r) => r.sel === ".bands > :nth-child(even) .rep-card");
    expect(cards).toBeTruthy();
    expect(cards!.body).toContain("background: transparent");
  });

  it("leaves no old band class in the app", () => {
    const root = join(__dirname, "..");
    const old = /bill-band|vote-band|detail-band/;
    const found: string[] = [];
    const walk = (dir: string) => {
      for (const name of readdirSync(dir)) {
        const p = join(dir, name);
        if (statSync(p).isDirectory()) walk(p);
        else if (/\.(tsx?|css)$/.test(p) && old.test(readFileSync(p, "utf8"))) found.push(p.replace(`${root}/`, ""));
      }
    };
    walk(join(root, "app"));
    walk(join(root, "components"));
    expect(found).toEqual([]);
  });
});
