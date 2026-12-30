// K-728: Ask AI on the dashboards, the slider's weeks, and district maps. Every mount draws the
// same fixed-height reserve and reads nothing on the server; the subject it passes is the one the
// facts builders and routes read. A dashboard's "Explain one panel" task names one panel in the
// subject id, a slider range names a trend's Monday weeks, and a chosen district names one map
// row. The map's links switch the panel already on the page; this file checks the subjects and the
// pickers, and the map and slider tests keep their own behaviour unchanged.
import { readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AskAiReserve, reserveLabels } from "@/components/ai/panel/AskAiReserve";
import { AskAiSection } from "@/components/ai/panel/AskAiSection";
import { AI_PART_PARAM, startingPart, subjectChoices, subjectHref } from "@/components/ai/panel/AskAiSubjectPanel";
import { SUBJECT_COPY } from "@/components/ai/panel/subject-copy";
import { SubjectPanelView, type SubjectPanelProps } from "@/components/ai/panel/SubjectPanelView";
import { initialState, type Viewer } from "@/components/ai/panel/subject-state";
import { isSubjectMount, subjectFrom } from "@/lib/ai/subjects/live";
import { parseSubjectParam, type SubjectPreset } from "@/lib/ai/subjects/presets";
import {
  subjectAtPart,
  subjectOutputsUrl,
  subjectParam,
  subjectPartAsOf,
  subjectTasks,
  startingSubjectPreset,
  type SubjectMount,
  type SubjectPart,
} from "@/lib/ai/subjects/panel";
import { dashboardMount, districtMapMount, nationalMount, trendMount } from "@/lib/ai/subjects/mounts";
import { weekSeries } from "@/lib/data/dashboardWeeks";
import { DistrictPanel, StatePanel } from "@/components/map/KestrelMap";
import { keepClear } from "@/components/map/MapParts";
import type { DistrictDatum, MapDatum } from "@/lib/map/modes";
import { COPY } from "@/lib/map/copy";

const WEB = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const AS_OF = "2026-12-09T12:00:00.000Z";
const EARLIER = "2026-12-01T08:00:00.000Z";
const DISTRICT = "44444444-4444-4444-8444-444444444444";

const SIGNED_OUT: Viewer = { signedIn: false, model: { kind: "none" } };

const PARTS: SubjectPart[] = [
  { value: "makeup", label: "Chamber makeup", asOf: AS_OF },
  { value: "pace", label: "Session pace", asOf: EARLIER },
];

const OVERVIEW: SubjectPreset = { task: "dashboard_overview", audience: "public", length: "words_100", format: "paragraph", language: "en" };
const PANEL: SubjectPreset = { task: "dashboard_panel", audience: "public", length: "words_100", format: "paragraph", language: "en" };
const PERSON: SubjectPreset = { task: "person_profile", audience: "public", length: "words_100", format: "paragraph", language: "en" };
const MAP_DISTRICT: SubjectPreset = { task: "map_district", audience: "public", length: "words_100", format: "paragraph", language: "en" };
const DEFAULTS = { audience: "public", length: "words_100", format: "paragraph", language: "en" } as const;

/** A legislature with nothing behind it, enough for StatePanel to draw its bills and its link. */
const LEGISLATURE = {
  abbr: "wa",
  reasons: {},
  name: "Washington",
  title: "Washington",
  kind: "state",
  sessionName: "2025-26 session",
  computedAt: new Date(AS_OF),
  sources: [{ adapter: "openstates", asOf: AS_OF }],
  timeZone: "America/Los_Angeles",
  notCurrent: [],
  figures: {},
  chambers: [],
  makeup: { computedAt: new Date(AS_OF), sources: [], notCurrent: [] },
  representation: {},
  senators: [],
} as never;

const DISTRICT_DATUM: DistrictDatum = {
  id: DISTRICT,
  map: "wa-lower",
  code: "1",
  name: "Legislative District 1",
  party: "dem",
  members: [],
  figures: {},
};

const MAP_DATUM: MapDatum = {
  key: "wa-lower",
  name: "Washington House",
  abbr: "wa",
  chamberId: "wa-lower",
  sponsoredBills: 0,
  bills: {},
  computedAt: AS_OF,
  sources: [{ adapter: "openstates", asOf: AS_OF }],
  sessions: { votes: null, bills: null },
  reasons: {},
};

afterEach(() => {
  vi.unstubAllGlobals();
});

/** The five picker labels and control kinds, as the reserve and the panel draw them. */
function frame(markup: string): string[] {
  return [...markup.matchAll(/class="(ask-ai-(?:body|pickers|field|label|control|help|status))"|<span class="ask-ai-label"[^>]*>([^<]+)</g)].map(
    (m) => m[1] ?? m[2] ?? "",
  );
}

function viewProps(over: Partial<SubjectPanelProps> = {}): SubjectPanelProps {
  const state = initialState(OVERVIEW, SIGNED_OUT);
  return {
    state,
    choices: subjectChoices(dashboardMount("wa", "bills", AS_OF, PARTS), OVERVIEW),
    taskHelp: "",
    facts: null,
    signInHref: "/sign-in",
    timeZone: "America/Los_Angeles",
    pageAsOf: AS_OF,
    hrefFor: () => "#ask-ai",
    onChoose: () => {},
    onPick: () => {},
    onGenerate: () => {},
    onStop: () => {},
    onRetryLoad: () => {},
    now: 0,
    ...over,
  };
}

describe("each mount draws the reserve and passes its subject", () => {
  const mounts: { name: string; mount: SubjectMount }[] = [
    { name: "national dashboard", mount: nationalMount(AS_OF) },
    { name: "scope dashboard", mount: dashboardMount("wa", "bills", AS_OF, PARTS) },
    { name: "trend range", mount: trendMount("wa", "bills", "2026-11-02", "2026-11-16", AS_OF) },
    { name: "district map", mount: districtMapMount("wa-lower", AS_OF) },
    { name: "one district", mount: districtMapMount("wa-lower", AS_OF, DISTRICT) },
  ];

  it("draws the heading, the intro, and only the fixed-height five-field reserve", () => {
    const reserve = frame(renderToStaticMarkup(<AskAiReserve />));
    for (const { name, mount } of mounts) {
      const out = renderToStaticMarkup(<AskAiSection subject={mount} />);
      expect(out, name).toContain(
        '<section class="section ask-ai" id="ask-ai" aria-labelledby="ask-ai-h"><h2 id="ask-ai-h" tabindex="-1">Ask AI</h2>',
      );
      expect(out, name).toContain(SUBJECT_COPY.subject_intro);
      expect(out, name).toContain('data-ask-ai="reserve"');
      expect(out, name).not.toContain('data-ask-ai="panel"');
      expect(frame(out), name).toEqual(reserve);
    }
  });

  it("passes the exact subject each page mounts", () => {
    expect(nationalMount(AS_OF)).toEqual({ kind: "dashboard", id: "national", asOf: AS_OF });
    expect(dashboardMount("wa", "all", AS_OF, PARTS)).toEqual({ kind: "dashboard", id: "wa", asOf: AS_OF, parts: PARTS });
    expect(dashboardMount("us", "bills", AS_OF).id).toBe("us.bills");
    expect(trendMount("wa", "bills", "2026-11-02", "2026-11-16", AS_OF)).toEqual({
      kind: "trend",
      id: "wa.bills@2026-11-02..2026-11-16",
      asOf: AS_OF,
    });
    expect(districtMapMount("wa-lower", AS_OF).id).toBe("wa-lower");
    expect(districtMapMount("wa-lower", AS_OF, DISTRICT).id).toBe(`wa-lower/${DISTRICT}`);
  });

  it("every mount id parses as the kind the routes read", () => {
    const cases: [SubjectMount, string][] = [
      [nationalMount(AS_OF), "dashboard"],
      [dashboardMount("wa", "bills", AS_OF), "dashboard"],
      [trendMount("wa", "bills", "2026-11-02", "2026-11-16", AS_OF), "trend"],
      [districtMapMount("wa-lower", AS_OF), "district_map"],
      [districtMapMount("wa-lower", AS_OF, DISTRICT), "district_map"],
    ];
    for (const [mount, kind] of cases) {
      const ref = parseSubjectParam(`${mount.kind}:${mount.id}`);
      expect(ref, mount.id).toMatchObject({ kind });
    }
  });
});

describe("the dashboard's Explain one panel task", () => {
  it("lists the scope's panels and shrinks the tasks where no part can be named", () => {
    expect(subjectChoices(dashboardMount("wa", "bills", AS_OF, PARTS), OVERVIEW).task?.map((t) => t.value)).toEqual([
      "dashboard_overview",
      "dashboard_panel",
    ]);
    // No parts and no part in the id: "Explain one panel" has nothing to name, so it is not offered.
    expect(subjectChoices(dashboardMount("wa", "bills", AS_OF), OVERVIEW).task?.map((t) => t.value)).toEqual(["dashboard_overview"]);
    expect(subjectTasks(districtMapMount("wa-lower", AS_OF))).toEqual(["map_read"]);
    expect(subjectTasks(districtMapMount("wa-lower", AS_OF, DISTRICT))).toEqual(["map_read", "map_district"]);
  });

  it("renders a Panel picker that lists the page's panels beside the five fixed fields", () => {
    const out = renderToStaticMarkup(
      <SubjectPanelView
        {...viewProps({
          state: initialState(PANEL, SIGNED_OUT),
          partPicker: {
            label: SUBJECT_COPY.part_label,
            value: "makeup",
            options: PARTS.map((p) => ({ value: p.value, label: p.label })),
            onChange: () => {},
          },
        })}
      />,
    );
    expect(out).toContain('aria-label="Panel"');
    expect(out).toContain('<option value="makeup" selected="">Chamber makeup</option>');
    expect(out).toContain('<option value="pace">Session pace</option>');
    // Five fixed fields in the reserve, one more only while a part task is chosen.
    expect((renderToStaticMarkup(<AskAiReserve />).match(/class="ask-ai-field"/g) ?? []).length).toBe(5);
    expect((out.match(/class="ask-ai-field"/g) ?? []).length).toBe(6);
  });

  it("opens on the task that fits the part the subject names", () => {
    expect(startingSubjectPreset(dashboardMount("wa", "bills", AS_OF, PARTS), DEFAULTS, null).task).toBe("dashboard_overview");
    expect(startingSubjectPreset(districtMapMount("wa-lower", AS_OF), DEFAULTS, null).task).toBe("map_read");
    expect(startingSubjectPreset(districtMapMount("wa-lower", AS_OF, DISTRICT), DEFAULTS, null).task).toBe("map_district");
    expect(
      startingSubjectPreset(dashboardMount("wa", "bills", AS_OF, PARTS), DEFAULTS, "dashboard_panel.public.words_100.paragraph.en", "makeup").task,
    ).toBe("dashboard_panel");
  });
});

describe("the part is the subject id's part", () => {
  const mount = dashboardMount("wa", "bills", AS_OF, PARTS);

  it("appends the chosen part, and removes it for a whole-subject task", () => {
    expect(subjectAtPart(mount, "makeup").id).toBe("wa.bills/makeup");
    expect(subjectAtPart(mount, null).id).toBe("wa.bills");
    expect(subjectAtPart(districtMapMount("wa-lower", AS_OF, DISTRICT), DISTRICT).id).toBe(`wa-lower/${DISTRICT}`);
  });

  it("reads the part's own as-of, so a newer panel does not make an older answer look stale", () => {
    expect(subjectPartAsOf(mount, "pace")).toBe(EARLIER);
    expect(subjectPartAsOf(mount, "makeup")).toBe(AS_OF);
    expect(subjectPartAsOf(mount, null)).toBe(AS_OF);
    expect(subjectPartAsOf(dashboardMount("wa", "bills", AS_OF), "pace")).toBe(AS_OF);
  });

  it("puts subject=<kind>:<base>/<part> in the outputs address and the generate body", () => {
    const one = subjectAtPart(mount, "makeup");
    const url = new URL(subjectOutputsUrl(one, PANEL), "https://kestrel.test");
    expect(url.pathname).toBe("/api/ai/outputs");
    expect(url.searchParams.get("subject")).toBe("dashboard:wa.bills/makeup");
    expect(url.searchParams.get("task")).toBe("dashboard_panel");
    expect(subjectParam(one)).toEqual({ subject: "dashboard:wa.bills/makeup" });
    expect(subjectParam(subjectAtPart(mount, null))).toEqual({ subject: "dashboard:wa.bills" });
  });
});

describe("the map's links name what the panel asks about", () => {
  it("offers the slider weeks and the chosen district in plain words, and draws them", () => {
    // Neon owns the final words (// COPY: Neon), so pin that they are there, not their wording.
    expect(COPY.askAiWeeks.trim()).not.toBe("");
    expect(COPY.askAiDistrict.trim()).not.toBe("");
    const weeks = renderToStaticMarkup(<StatePanel l={LEGISLATURE} mode="bills" chamber="lower" onAskAi={() => {}} />);
    expect(weeks).toContain(COPY.askAiWeeks);
    expect(weeks).toContain('data-ask-ai-weeks=""');
    // A state panel the page does not connect draws no link at all.
    const noWeeks = renderToStaticMarkup(<StatePanel l={LEGISLATURE} mode="bills" chamber="lower" />);
    expect(noWeeks).not.toContain('data-ask-ai-weeks=""');
    const district = renderToStaticMarkup(
      <DistrictPanel d={DISTRICT_DATUM} map={MAP_DATUM} linkMap={false} askAi />,
    );
    expect(district).toContain(COPY.askAiDistrict);
    expect(district).toContain('data-ask-ai-district=""');
    const noDistrict = renderToStaticMarkup(<DistrictPanel d={DISTRICT_DATUM} map={MAP_DATUM} linkMap={false} />);
    expect(noDistrict).not.toContain('data-ask-ai-district=""');
    // Both are full-size touch targets on the phone sheet (finding 15).
    expect(weeks).toContain('class="btn link kmap-ask-ai"');
    expect(district).toContain('class="btn link kmap-ask-ai"');
  });

  it("keeps a chosen point clear of the phone sheet at 640 px", () => {
    vi.stubGlobal("window", { matchMedia: () => ({ matches: true }) });
    const frame = {
      clientWidth: 640,
      clientHeight: 500,
      querySelector: () => null,
      getBoundingClientRect: () => ({ left: 0, top: 0, right: 640, bottom: 500 }),
    } as unknown as HTMLElement;
    // The sheet covers the foot of the frame (panelCover: 500 - min(310, 390) = 190).
    expect(keepClear(frame, { x: 320, y: 480 })).not.toBeNull();
    expect(keepClear(frame, { x: 320, y: 20 })).toBeNull();
  });

  it("mounts the panel on each page with the subject helper, not a page read", () => {
    const pages: [string, RegExp][] = [
      ["app/(public)/dashboards/(index)/page.tsx", /nationalMount\(counted/],
      ["app/(public)/dashboards/[scope]/page.tsx", /dashboardMount\(scope, type, aiAsOf, aiParts\)/],
      ["app/(public)/dashboards/districts/[map]/page.tsx", /districtMapMount\(m\.key/],
    ];
    for (const [file, mount] of pages) {
      const page = readFileSync(join(WEB, file), "utf8");
      expect(page, file).toContain("<AskAiSection");
      expect(page, file).toMatch(mount);
      // A page render reads nothing for AI (rule 25).
      expect(page, file).not.toMatch(/factsBuilder|readSubjectOutputs|api\/ai\/(?:facts|outputs)/);
    }
    const map = readFileSync(join(WEB, "components/map/KestrelMap.tsx"), "utf8");
    expect(map).toContain("trendMount(abbr");
    expect(map).toContain("districtMapMount(map.key");
    // The map keeps its own layout and loading; the links are side-panel buttons, not overlays.
    expect(map).toContain('data-ask-ai-weeks=""');
    expect(map).toContain('data-ask-ai-district=""');
    // The trend asks with the state's own count time, inside the series' handles (finding 2, 11).
    expect(map).toContain("series.states[abbr]?.computedAt");
    expect(map).toContain("clampSpan(span, series.weeks)");
  });
});

describe("the part's address", () => {
  const mount = dashboardMount("wa", "bills", AS_OF, PARTS);

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("reads ai_part only when it names a part the page offers", () => {
    const address = (search: string) => vi.stubGlobal("window", { location: { search } });
    address(`?${AI_PART_PARAM}=pace`);
    expect(startingPart(mount)).toBe("pace");
    // A value the page does not offer, and the side panel's own `panel`, are both ignored.
    address(`?${AI_PART_PARAM}=not-a-panel`);
    expect(startingPart(mount)).toBe("makeup");
    address("?panel=pace");
    expect(startingPart(mount)).toBe("makeup");
  });

  it("keeps a district's own part over anything in the address", () => {
    vi.stubGlobal("window", { location: { search: `?${AI_PART_PARAM}=makeup` } });
    expect(startingPart(districtMapMount("wa-lower", AS_OF, DISTRICT))).toBe(DISTRICT);
  });

  it("writes or deletes ai_part only for a mount that lists parts, never touching panel", () => {
    const href = "https://kestrel.test/people/1111?panel=/bills/wa/2025/hb-1000&ref=kept";
    // A person mount writes exactly what it did before K-728: `ai`, the hash, and nothing else.
    const person = new URL(subjectHref(href, PERSON, null, false), "https://kestrel.test");
    expect(person.searchParams.get("ai")).toBe("person_profile.public.words_100.paragraph.en");
    expect(person.searchParams.get("panel")).toBe("/bills/wa/2025/hb-1000");
    expect(person.searchParams.get("ref")).toBe("kept");
    expect(person.searchParams.has(AI_PART_PARAM)).toBe(false);
    expect(person.hash).toBe("#ask-ai");
    // A district page's part is its id, so it is not written into the address either.
    const district = new URL(subjectHref(href, MAP_DISTRICT, DISTRICT, false), "https://kestrel.test");
    expect(district.searchParams.has(AI_PART_PARAM)).toBe(false);
    expect(district.searchParams.get("panel")).toBe("/bills/wa/2025/hb-1000");
    // A dashboard that lists parts writes its chosen part, and clears it for a whole-subject task.
    const part = new URL(subjectHref("https://kestrel.test/dashboards/wa?panel=side", PANEL, "makeup", true), "https://kestrel.test");
    expect(part.searchParams.get(AI_PART_PARAM)).toBe("makeup");
    expect(part.searchParams.get("panel")).toBe("side");
    const whole = new URL(
      subjectHref("https://kestrel.test/dashboards/wa?panel=side&ai_part=pace", OVERVIEW, null, true),
      "https://kestrel.test",
    );
    expect(whole.searchParams.has(AI_PART_PARAM)).toBe(false);
    expect(whole.searchParams.get("panel")).toBe("side");
  });

  it("reserves the part picker's sixth field only when the address names the part task", () => {
    const five = renderToStaticMarkup(<AskAiSection subject={mount} />);
    expect((five.match(/class="ask-ai-field"/g) ?? []).length).toBe(5);
    const six = renderToStaticMarkup(<AskAiSection subject={mount} reservePart />);
    expect((six.match(/class="ask-ai-field"/g) ?? []).length).toBe(6);
    expect(six).toContain(SUBJECT_COPY.part_label);
    expect(reserveLabels()).toHaveLength(5);
    expect(reserveLabels(6)).toHaveLength(6);
    expect(reserveLabels(6)[5]).toBe(SUBJECT_COPY.part_label);
  });
});

describe("the dashboard's bands keep their order", () => {
  it("puts Ask AI after District maps and Executive orders, as the last band", () => {
    const page = readFileSync(join(WEB, "app/(public)/dashboards/[scope]/page.tsx"), "utf8");
    const ask = page.indexOf("<AskAiSection");
    expect(ask).toBeGreaterThan(page.indexOf(">District maps<"));
    expect(ask).toBeGreaterThan(page.indexOf(">Executive orders<"));
    // No further <section> after it: every existing band keeps its nth-of-type colour.
    expect(page.slice(ask)).not.toContain("<section");
    // The six remaining blocks (the two headings and their bodies) close before the panel.
    expect(page.lastIndexOf("</section>", ask)).toBeLessThan(ask);
  });

  it("offers no District map part, though its panel still sets the page's as-of", () => {
    const page = readFileSync(join(WEB, "app/(public)/dashboards/[scope]/page.tsx"), "utf8");
    expect(page).toMatch(/\.filter\(\(p\) => p\.panel !== null && p\.name !== "district_map"\)/);
    expect(page).toContain('const aiAsOf = newestAsOf(...d.panels.map((p) => p.panel?.computedAt ?? null));');
  });

  it("reserves the part picker's sixth field when the address names the part task", () => {
    const page = readFileSync(join(WEB, "app/(public)/dashboards/[scope]/page.tsx"), "utf8");
    expect(page).toContain('(one(sp.ai) ?? "").split(".")[0] === "dashboard_panel"');
    expect(page).toContain("reservePart={askedPartTask}");
  });
});

describe("a same-page event switches the panel's subject", () => {
  const person: SubjectMount = { kind: "person", id: "11111111-1111-4111-8111-111111111111", asOf: AS_OF };

  it("takes a live subject and ignores a bill version or an unknown kind", () => {
    const district = districtMapMount("wa-lower", AS_OF, DISTRICT);
    expect(subjectFrom(person, district)).toBe(district);
    expect(subjectFrom(person, { kind: "person", id: person.id })).toBe(person);
    expect(subjectFrom(person, { kind: "bill_version", id: "v1", asOf: AS_OF })).toBe(person);
    expect(subjectFrom(person, { kind: "not_a_kind", id: "x", asOf: AS_OF })).toBe(person);
    // A bill panel has no subject, so it ignores the event (finding 14).
    expect(subjectFrom(undefined, district)).toBeUndefined();
    expect(isSubjectMount({ kind: "dashboard", id: "national", asOf: null })).toBe(true);
    expect(isSubjectMount({ kind: "bill_version", id: "v1", asOf: null })).toBe(false);
  });
});

describe("each state's weeks carry their own count time", () => {
  it("stores the scope's computedAt, so a quiet state's trend is not called stale at once", async () => {
    const WA_AT = "2026-12-09T12:00:00.000Z";
    const OR_AT = "2026-11-01T08:00:00.000Z";
    const row = (scope: string, computed: string) => ({
      scope,
      week: "2026-12-07",
      i: 1,
      e: 0,
      ie: 0,
      a: 2,
      b: 1,
      computed,
    });
    const client = {
      query: async (sql: string) =>
        sql.includes("core.sessions") ? { rows: [{ earliest: null }] } : { rows: [row("wa", WA_AT), row("or", OR_AT)] },
    };
    const series = await weekSeries(client as never, "all");
    expect(series.states.wa?.computedAt).toBe(WA_AT);
    expect(series.states.or?.computedAt).toBe(OR_AT);
    // The trend mount asks with that state's time, not the newest across the series.
    expect(trendMount("or", "all", "2026-11-02", "2026-11-16", series.states.or!.computedAt!).asOf).toBe(OR_AT);
  });
});
