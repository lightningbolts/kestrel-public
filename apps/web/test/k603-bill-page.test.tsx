// K-603: the bill page's one-chamber resolutions, a clamped title with the official title under
// "What it does", readable hearings on a phone, joined U.S. bill-text lines, and the connections
// graph's labels and phone default.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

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

const fixture = vi.hoisted(() => ({
  shared: null as unknown,
  simpleResolution: false,
}));

vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => null }));
vi.mock("@/lib/data/reps", async (orig) => ({ ...(await orig<object>()), readDistrictCookie: async () => null }));
vi.mock("@/app/(public)/bills/[state]/[session]/[id]/resolution", () => ({
  billIsSimpleResolution: async () => fixture.simpleResolution,
  billClassification: async () => [],
}));
vi.mock("@/lib/data/pageLoads", async (orig) => ({
  ...(await orig<object>()),
  loadBill: async () => fixture.shared,
  loadBillVersions: async () => ({ versions: [], summaries: [] }),
  loadBillMachineText: async () => ({ detail: null, related: [], lengths: [] }),
  loadBillFiscal: async () => ({ packages: [], read: null }),
  loadBillSignIns: async () => ({ hearings: [], read: null }),
  loadBillGraph: async () => null,
  loadBillStatutes: async () => [],
  loadMemberCasts: async () => [],
  loadVotePage: async () => null,
}));
vi.mock("@/lib/data/compare", async (orig) => ({ ...(await orig<object>()), loadPolicySpread: async () => [] }));

import BillPage, { generateMetadata } from "@/app/(public)/bills/[state]/[session]/[id]/page";
import EmbedCard from "@/app/embed/bills/[state]/[session]/[id]/page";
import { BillGraph, edgeLabel, graphStartsAsList } from "@/components/BillGraph";
import { joinParagraphLines } from "@/components/BillText";
import { WeighIn } from "@/components/WeighIn";
import { isSimpleResolution, RESOLUTION_STAGES } from "@/lib/stages";
import type { BillGraphData } from "@/lib/data/billGraph";

const TZ = "America/Los_Angeles";
const params = (id = "sr-8701") => Promise.resolve({ state: "wa", session: "2025-2026", id });

type SharedOverrides = {
  bill?: Record<string, unknown>;
  actions?: { id: string; actedOn: string; chamberId: string | null; actor: string; description: string }[];
  stages?: { from: string; to: string; occurredOn: string | null }[];
  hearings?: Record<string, unknown>[];
};

function shared(overrides: SharedOverrides = {}) {
  const bill = {
    id: "bill-1",
    identifier: "SR 8701",
    title: "Commending the Washington State Senate pages.",
    shortTitle: null,
    description: null,
    jurisdictionId: "ocd-jurisdiction/wa",
    jurisdictionName: "Washington",
    abbr: "wa",
    timeZone: TZ,
    sessionName: "2025-26 Regular Session",
    sessionIdentifier: "2025-2026",
    billType: "SR",
    baseNumber: 8701,
    stage: "passed_origin",
    lastLive: null,
    originChamberId: "wa-upper",
    introducedOn: "2025-01-15",
    lastActionOn: "2026-03-05",
    adapter: "wa-wslws",
    asOf: new Date("2026-03-06T12:00:00Z"),
    ...overrides.bill,
  };
  return {
    bill,
    actions: overrides.actions ?? [
      { id: "a1", actedOn: "2025-01-15", chamberId: "wa-upper", actor: "chamber", description: "Introduced." },
      { id: "a2", actedOn: "2026-03-05", chamberId: "wa-upper", actor: "chamber", description: "Adopted." },
    ],
    stages: overrides.stages ?? [
      { from: "introduced", to: "introduced", occurredOn: "2025-01-15" },
      { from: "introduced", to: "passed_origin", occurredOn: "2026-03-05" },
    ],
    chambers: [
      { id: "wa-upper", kind: "upper", name: "Senate", seats: 49 },
      { id: "wa-lower", kind: "lower", name: "House", seats: 98 },
    ],
    votes: { votes: [], counts: [] },
    sponsors: [],
    hearings: overrides.hearings ?? [],
    pastHearings: [],
    links: [],
    lastRead: null,
    key: { session: "2025-2026", baseNumber: 8701, sessionEnded: false },
    currentSessionIdentifier: "2025-2026",
  };
}

async function page(sharedData: unknown): Promise<string> {
  fixture.shared = sharedData;
  const element = await (BillPage as unknown as (p: unknown) => Promise<React.ReactElement>)({
    params: params(),
    searchParams: Promise.resolve({}),
  });
  return renderToStaticMarkup(element);
}

describe("a one-chamber resolution (F13)", () => {
  it("is only the plain resolution classification, not a joint or concurrent one", () => {
    expect(isSimpleResolution(["resolution"])).toBe(true);
    expect(isSimpleResolution(["bill"])).toBe(false);
    expect(isSimpleResolution(["joint resolution"])).toBe(false);
    expect(isSimpleResolution(["concurrent resolution"])).toBe(false);
    expect(RESOLUTION_STAGES).toEqual(["introduced", "passed_origin"]);
  });

  it("shows Introduced and Adopted, says it was adopted, and hides the fiscal and sign-in panels", async () => {
    fixture.simpleResolution = true;
    const html = await page(shared());
    expect(html).toContain('aria-label="Stage: Adopted, 2 of 2 steps"');
    expect(html).toContain('<span class="st-name"><abbr title="Filed, and waiting for its chamber to act.">Introduced</abbr></span>');
    expect(html).toContain('<span class="st-name"><abbr title="Its chamber adopted it. A resolution of one chamber goes no further.">Adopted</abbr></span>');
    expect(html).toContain("This resolution was adopted on March 5, 2026 and needs no further action.");
    expect(html).not.toContain("Fiscal note");
    expect(html).not.toContain("Who signed in");
    // The 8-step bill path is gone.
    expect(html).not.toContain('aria-label="Stage: Passed origin chamber, 4 of 8 steps"');
  });

  it("keeps the full bill path for a joint resolution", async () => {
    fixture.simpleResolution = false;
    const html = await page(shared());
    expect(html).toContain('aria-label="Stage: Passed origin chamber, 4 of 8 steps"');
    expect(html).toContain("Fiscal note");
    expect(html).toContain("Who signed in");
    expect(html).not.toContain("This resolution was adopted");
  });
});

describe("a very long official title (F14)", () => {
  const title =
    "AN ACT Relating to authorizing the department of transportation to establish a program for the " +
    "construction and maintenance of pedestrian and bicycle facilities along state highways; amending " +
    "RCW 47.30.010 and 47.30.020; adding a new section to chapter 47.30 RCW; and providing an effective date.";

  it("clamps the H1 and puts the official title under What it does", async () => {
    fixture.simpleResolution = false;
    const html = await page(
      shared({
        bill: { identifier: "HB 2892", title, shortTitle: null, description: null, stage: "in_committee" },
      }),
    );
    expect(html).toContain(`<h1><span class="bill-title-clamp">${title}</span></h1>`);
    expect(html).toContain(`<p class="lede m-0">${title}</p>`);
    expect(html).not.toContain("No official description is on file yet.");
  });

  it("cuts the tab title at 120 characters with an ellipsis", async () => {
    fixture.shared = shared({ bill: { identifier: "HB 2892", title, shortTitle: null, description: null } });
    const meta = await generateMetadata({ params: params("hb-2892") });
    const tab = String(meta.title);
    expect(tab.length).toBeLessThanOrEqual(120);
    expect(tab.endsWith("…")).toBe(true);
  });
});

describe("the hearings table on a phone (F12)", () => {
  it("stacks each row with a label per cell", async () => {
    fixture.simpleResolution = false;
    const hearing = {
      id: "h1",
      sourceKey: "h1",
      day: "2026-03-10",
      time: "10:00 AM PST",
      startsAt: new Date("2026-03-10T18:00:00Z"),
      timeZone: TZ,
      kind: "committee",
      committeeId: "c1",
      committeeName: "Senate Rules Committee",
      chamberName: "Senate",
      location: "Senate Hearing Room 1",
      status: "scheduled",
      agendaUrl: null,
      abbr: "wa",
      items: [
        {
          billId: "bill-1",
          identifier: "SR 8701",
          path: "/bills/wa/2025-2026/sr-8701",
          title: "Commending the Washington State Senate pages.",
          kind: "public_hearing",
          description: null,
          baseNumber: 8701,
          session: "2025-2026",
        },
      ],
      adapter: "wa-wslws",
      asOf: new Date("2026-03-06T12:00:00Z"),
    };
    const html = await page(shared({ hearings: [hearing] }));
    expect(html).toContain('<table class="t bill-hearings stack">');
    expect(html).toContain('data-label="Committee"');
    expect(html).toContain('data-label="Type"');
  });
});

describe("the bill-text line joiner (F23)", () => {
  it("keeps subsection and blank-line breaks and joins the rest", () => {
    const lines = [
      "The department shall",
      "issue a permit.",
      "(a) A person may",
      "apply to the department.",
      "",
      "SEC. 2. This act takes effect",
      "on July 1, 2027.",
    ];
    expect(joinParagraphLines(lines.join("\n"))).toEqual([
      "The department shall issue a permit.",
      "(a) A person may apply to the department.",
      "SEC. 2. This act takes effect on July 1, 2027.",
    ]);
  });

  it("keeps a stored paragraph break after a sentence", () => {
    expect(joinParagraphLines("Sec. 1. A landlord must serve notice.\nThe notice must state the rent owed.")).toEqual([
      "Sec. 1. A landlord must serve notice.",
      "The notice must state the rent owed.",
    ]);
  });
});

describe("the connections graph (F11)", () => {
  const graph: BillGraphData = {
    centerId: "00000000-0000-0000-0000-000000000001",
    nodes: [
      {
        id: "00000000-0000-0000-0000-000000000001",
        identifier: "HB 1001",
        title: "Clean energy standards",
        abbr: "wa",
        session: "2025-26",
        sessionName: "2025-26 Regular",
        path: "/bills/wa/2025-26/hb-1001",
      },
      {
        id: "00000000-0000-0000-0000-000000000002",
        identifier: "HB 1010",
        title: "Grid storage standards",
        abbr: "wa",
        session: "2025-26",
        sessionName: "2025-26 Regular",
        path: "/bills/wa/2025-26/hb-1010",
      },
    ],
    edges: [{ from: "00000000-0000-0000-0000-000000000001", to: "00000000-0000-0000-0000-000000000002", kind: "similar_state", similarity: 0.85 }],
    relatedAt: null,
    hasRelations: false,
    hasRelated: true,
  };

  it("writes a similarity edge's percent and nothing for a numberless kind", () => {
    expect(edgeLabel("similar_state", 0.85)).toBe("85%");
    expect(edgeLabel("similar_other_state", 0.76)).toBe("76%");
    expect(edgeLabel("similar_state")).toBe("");
    expect(edgeLabel("policy", 0.91)).toBe("");
  });

  it("opens on the List below 640 px unless the reader asks for the graph", () => {
    expect(graphStartsAsList(375)).toBe(true);
    expect(graphStartsAsList(639)).toBe(true);
    expect(graphStartsAsList(640)).toBe(false);
    expect(graphStartsAsList(1280)).toBe(false);
    // Phones read the List only, so the switch that would claim "Graph" is hidden there.
    expect(readFileSync(join(__dirname, "..", "app", "styles", "bill-page.css"), "utf8")).toMatch(
      /@media \(max-width: 639px\) \{ \.bill-conn-controls \.seg \{ display: none; \} \}/,
    );
    expect(readFileSync(join(__dirname, "..", "components", "BillConnections.tsx"), "utf8")).not.toContain('className="box pad"');
  });

  it("draws no middle dot and no duplicate list link", () => {
    const html = renderToStaticMarkup(
      <BillGraph initial={graph} overlay={null} fallback={<p>List fallback</p>} />,
    );
    expect(html).not.toContain(" · ");
    expect(html).not.toContain("Read this as a list instead");
  });
});

describe("the embed card (F37)", () => {
  it("names the state in a card heading", () => {
    const html = renderToStaticMarkup(
      <WeighIn
        card
        billIdentifier="HB 2114"
        stateName="Washington"
        hearing={null}
        close={null}
        signupUrl={null}
        hasSignupLink={false}
        commentUrl={null}
        seats={null}
        timeZone={TZ}
      />,
    );
    expect(html).toContain("<h3>How to weigh in on Washington HB 2114</h3>");
  });

  it("uses the bill page's closed-bill sentence for a final bill", async () => {
    fixture.simpleResolution = false;
    const enacted = shared({
      bill: {
        identifier: "HB 2114",
        stage: "enacted",
        lastActionOn: "2026-04-01",
      },
      actions: [
        { id: "a1", actedOn: "2026-03-01", chamberId: "wa-lower", actor: "chamber", description: "Passed." },
        { id: "a2", actedOn: "2026-04-01", chamberId: null, actor: "executive", description: "Chapter 260, 2026 Laws." },
      ],
      stages: [{ from: "to_executive", to: "enacted", occurredOn: "2026-04-01" }],
    });
    fixture.shared = enacted;
    const element = await (EmbedCard as unknown as (p: unknown) => Promise<React.ReactElement>)({
      params: params("hb-2114"),
    });
    const html = renderToStaticMarkup(element);
    expect(html).toContain("<h3>How to weigh in on Washington HB 2114</h3>");
    expect(html).toContain("This bill became law on Apr 1, 2026 as Chapter 260, 2026 Laws.");
    expect(html).not.toContain("No hearing scheduled.");
  });
});
