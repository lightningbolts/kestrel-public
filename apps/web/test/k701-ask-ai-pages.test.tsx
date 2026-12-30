// K-701: the bill page and the text page with the Ask AI panel (decision 0682). The server render
// keeps the plain-English summary box as it was and adds only the panel's fixed placeholder under
// it: no AI data is read when the page opens (rule 25), and no request is sent. The on-device
// input route needs a session.
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";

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

const fixture = vi.hoisted(() => ({ shared: null as unknown, versions: null as unknown, aiReads: 0 }));

vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => null }));
vi.mock("@/lib/data/reps", async (orig) => ({ ...(await orig<object>()), readDistrictCookie: async () => null }));
vi.mock("@/app/(public)/bills/[state]/[session]/[id]/resolution", () => ({
  billIsSimpleResolution: async () => false,
  billClassification: async () => [],
}));
vi.mock("@/lib/data/pageLoads", async (orig) => ({
  ...(await orig<object>()),
  loadBill: async () => fixture.shared,
  loadBillVersions: async () => fixture.versions,
  loadBillText: async () => ({ ...(fixture.versions as object), shown: (fixture.versions as { versions: unknown[] }).versions[1], text: null, pair: null, diff: null, steps: [] }),
  loadTextFinal: async () => null,
  loadBillMachineText: async () => ({ detail: null, related: [], lengths: [] }),
  loadBillFiscal: async () => ({ packages: [], read: null }),
  loadBillSignIns: async () => ({ hearings: [], read: null }),
  loadBillGraph: async () => null,
  loadBillStatutes: async () => [],
  loadMemberCasts: async () => [],
  loadVotePage: async () => null,
}));
vi.mock("@/lib/data/compare", async (orig) => ({ ...(await orig<object>()), loadPolicySpread: async () => [] }));
// Any AI read on page open would be counted here.
vi.mock("@/lib/ai/server/store", async (orig) => {
  const real = await orig<Record<string, unknown>>();
  return {
    ...real,
    readOutputs: async () => {
      fixture.aiReads++;
      return [];
    },
  };
});
vi.mock("@/lib/ai/facts", () => ({
  voteFacts: async () => {
    fixture.aiReads++;
    return null;
  },
}));

import BillPage from "@/app/(public)/bills/[state]/[session]/[id]/page";
import TextPage from "@/app/(public)/bills/[state]/[session]/[id]/text/page";
import { GET as inputRoute } from "@/app/api/ai/input/route";
import { COPY } from "@/components/ai/panel/copy";

const TZ = "America/Los_Angeles";
const V1 = "00000000-0000-4000-8000-000000000001";
const V2 = "00000000-0000-4000-8000-000000000002";
const params = () => Promise.resolve({ state: "wa", session: "2025-2026", id: "hb-1000" });

function shared() {
  return {
    bill: {
      id: "bill-1",
      identifier: "HB 1000",
      title: "Concerning eviction notices.",
      shortTitle: null,
      description: "Requires eviction notices by certified mail.",
      jurisdictionId: "ocd-jurisdiction/wa",
      jurisdictionName: "Washington",
      abbr: "wa",
      timeZone: TZ,
      sessionName: "2025-26 Regular Session",
      sessionIdentifier: "2025-2026",
      billType: "HB",
      baseNumber: 1000,
      stage: "in_committee",
      lastLive: null,
      originChamberId: "wa-lower",
      introducedOn: "2025-01-15",
      lastActionOn: "2026-02-05",
      adapter: "wa-wslws",
      asOf: new Date("2026-03-06T12:00:00Z"),
    },
    actions: [{ id: "a1", actedOn: "2025-01-15", chamberId: "wa-lower", actor: "chamber", description: "Introduced." }],
    stages: [{ from: "introduced", to: "introduced", occurredOn: "2025-01-15" }],
    chambers: [
      { id: "wa-upper", kind: "upper", name: "Senate", seats: 49 },
      { id: "wa-lower", kind: "lower", name: "House", seats: 98 },
    ],
    votes: { votes: [], counts: [] },
    sponsors: [],
    hearings: [],
    pastHearings: [],
    links: [],
    lastRead: null,
    key: { session: "2025-2026", baseNumber: 1000, sessionEnded: false },
    currentSessionIdentifier: "2025-2026",
  };
}

const version = (id: string, label: string, hasText: boolean) => ({
  id,
  label,
  note: null,
  versionDate: "2025-01-15",
  url: `https://lawfilesext.leg.wa.gov/${label}.pdf`,
  pageCount: 2,
  hasText,
  fromScan: false,
  readAt: new Date("2026-03-01T12:00:00Z"),
});

const PLAIN = "Requires landlords to serve eviction notices by certified mail.";

function versions(withText = true) {
  return {
    versions: [version(V1, "Original bill", true), version(V2, "Substitute bill", withText)],
    summaries: [
      {
        versionId: V2,
        compareToId: null,
        style: "plain",
        model: "gemini-2.5-flash",
        promptVersion: "p1",
        body: PLAIN,
        createdAt: new Date("2026-03-02T12:00:00Z"),
        sentences: null,
        spanish: null,
      },
    ],
  };
}

async function render(page: unknown, query: Record<string, string> = {}): Promise<string> {
  const element = await (page as (p: unknown) => Promise<React.ReactElement>)({ params: params(), searchParams: Promise.resolve(query) });
  return renderToStaticMarkup(element);
}

afterEach(() => {
  vi.unstubAllGlobals();
  fixture.aiReads = 0;
});

describe("the bill page", () => {
  it("keeps the summary box and puts only the placeholder under it, reading no AI data", async () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal("fetch", fetchSpy);
    fixture.shared = shared();
    fixture.versions = versions();
    const html = await render(BillPage);
    const summary = html.indexOf('<section class="section" id="summary"><h2>Plain-English summary</h2>');
    const ask = html.indexOf('<section class="section ask-ai" id="ask-ai" aria-labelledby="ask-ai-h"><h2 id="ask-ai-h">Ask AI</h2>');
    const stands = html.indexOf('aria-labelledby="stands-h"');
    expect(summary).toBeGreaterThan(0);
    expect(ask).toBeGreaterThan(summary);
    expect(stands).toBeGreaterThan(ask);
    // The summary box itself, as before.
    expect(html).toContain(`<p class="summary">${PLAIN}</p>`);
    expect(html.slice(summary, ask)).not.toContain("ask-ai");
    // Only the placeholder, with no control, answer, or prompt in it.
    const section = html.slice(ask, stands);
    expect(section).toContain('data-ask-ai="reserve"');
    expect(section).not.toContain('data-ask-ai="panel"');
    expect(section).not.toMatch(/<select|<button|ask-ai-answer/);
    expect(section).not.toContain(COPY.signed_out_prompt);
    expect(fixture.aiReads).toBe(0);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("a version with no stored text gets the empty line in place of the controls", async () => {
    fixture.shared = shared();
    // No summary, and the newest version has no text: the panel is about the newest with text.
    fixture.versions = { ...versions(false), summaries: [] };
    const withOlder = await render(BillPage);
    expect(withOlder).toContain('data-ask-ai="reserve"');
    fixture.versions = { versions: [version(V2, "Substitute bill", false)], summaries: [] };
    const none = await render(BillPage);
    expect(none).toContain(COPY.empty_no_text);
    expect(none).not.toContain('data-ask-ai="reserve"');
  });
});

describe("the text page", () => {
  it("puts the placeholder under the shown version's summary, reading no AI data", async () => {
    fixture.shared = shared();
    fixture.versions = versions();
    const html = await render(TextPage, { version: V2 });
    const summary = html.indexOf(PLAIN);
    const ask = html.indexOf('<h3 id="ask-ai-h">Ask AI</h3>');
    expect(summary).toBeGreaterThan(0);
    expect(ask).toBeGreaterThan(summary);
    expect(html).toContain('data-ask-ai="reserve"');
    expect(fixture.aiReads).toBe(0);
  });
});

describe("GET /api/ai/input", () => {
  it("answers 401 without a session", async () => {
    const res = await inputRoute(new Request(`https://kestrel.test/api/ai/input?version=${V2}&task=summary`));
    expect(res.status).toBe(401);
  });
});
