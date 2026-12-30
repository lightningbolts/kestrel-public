// K-87 (UI test 2026-11-25, F-29 and F-07): a map mode or seat color changes on the client, and the
// page's links keep in step with the address. docs/decisions/0126-map-modes-on-the-client.md
import { readFileSync } from "node:fs";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { MakeupChart } from "@/components/MakeupChart";
import { Pager } from "@/components/Pager";
import { withLive } from "@/lib/liveQuery";
import { MAP_KEYS, initialState, mapHref, mapQuery } from "@/lib/map/state";
import type { Seat } from "@/lib/seats";

const read = (p: string) => readFileSync(new URL(`../${p}`, import.meta.url), "utf8");

describe("a choice made on the client keeps the page's links in step (F-29, F-07)", () => {
  it("takes each kept key from the live address, and leaves the rest of the link alone", () => {
    const live = new URLSearchParams("view=states&mode=pace&sort=name");
    expect(withLive("/dashboards?view=states&mode=bills&sort=introduced&dir=desc", live, MAP_KEYS)).toBe(
      "/dashboards?view=states&mode=pace&sort=introduced&dir=desc",
    );
    // A key the address no longer has is dropped; the hash stays.
    expect(withLive("/people?leg=wa&color=tenure#makeup", new URLSearchParams("leg=wa"), ["color"])).toBe("/people?leg=wa#makeup");
    expect(withLive("/people?leg=wa#makeup", new URLSearchParams("color=committee"), ["color"])).toBe("/people?leg=wa&color=committee#makeup");
    // Outside the router (no live address) the server's link is unchanged.
    expect(withLive("/people?color=tenure", null, ["color"])).toBe("/people?color=tenure");
  });

  it("writes the map's state as a working address for each view", () => {
    const s = initialState({ mode: "representation", chamber: "upper" });
    expect(mapQuery(s)).toMatchObject({ view: "states", mode: "representation", chamber: "upper", layer: null, overlay: null, score: null });
    expect(mapHref({ ...s, view: "districts", overlay: "score", score: "missed_rate" })).toBe(
      "/dashboards?view=districts&mode=representation&chamber=upper&layer=lower&overlay=score&score=missed_rate",
    );
    // What the address says, the page opens to.
    const back = initialState(Object.fromEntries(new URL(mapHref({ ...s, mode: "pace" }), "https://x").searchParams));
    expect(back).toMatchObject({ view: "states", mode: "pace" });
  });

  it("the map changes mode with no navigation: state and replaceState, never a router push", () => {
    const src = read("components/map/KestrelMap.tsx");
    expect(src).toContain("replaceQuery(mapQuery(s))");
    expect(src).not.toMatch(/router\.(push|replace)|useRouter|location\.(assign|href\s*=)/);
    // The URL is written from an effect, not from inside a state updater.
    expect(src).not.toMatch(/setS\(\(prev\) => \{[^}]*replaceQuery/);
    // The sort links under the map read the mode from the address.
    expect(read("components/NationalMap.tsx")).toMatch(/<QueryLink href=\{sortHref\([^)]*\)\} keep=\{MAP_KEYS\}/);
  });

  it("the makeup chart switches color in place, and every choice is still a link", () => {
    const seat = (key: string, party: string, years: number): Seat => ({
      key,
      personId: null,
      name: key,
      title: "Rep.",
      party,
      district: "1",
      position: null,
      brokeWithParty: false,
      committeeKind: "policy",
      tenureYears: years,
      termYears: 2,
      unity: null,
      onCommittee: null,
      chair: false,
    });
    const seats = [seat("a", "Democratic", 1), seat("b", "Republican", 12)];
    const modes = [
      { value: "party" as const, label: "Party", href: "/people#makeup" },
      { value: "tenure" as const, label: "Tenure", href: "/people?color=tenure#makeup" },
    ];
    const html = renderToStaticMarkup(
      <MakeupChart seats={seats} mode="tenure" modes={modes} label="Seats" center={null} empty={<p>none</p>} />,
    );
    expect(html).toContain('href="/people?color=tenure#makeup"');
    expect(html).toContain('href="/people#makeup"');
    expect(html).toMatch(/aria-current="page"[^>]*>Tenure</);
    expect(html).toContain("seat-svg");
    const src = read("components/MakeupChart.tsx");
    expect(src).toContain("onNavigate={choose}");
    expect(src).toContain("replaceQuery({ color:");
    // The people page draws the chart through it, and its other links keep the live color.
    const page = read("app/(public)/people/(index)/page.tsx");
    expect(page).toContain("<MakeupChart");
    expect(page).not.toMatch(/label="Color seats by"/);
    expect(page).toContain('<LiveHidden name="color"');
    expect(page.match(/keep=\{\["color"\]\}/g)?.length).toBeGreaterThanOrEqual(4);
  });

  it("a pager told to keep a key renders the same links outside the router", () => {
    const html = renderToStaticMarkup(<Pager summary="Members 1 to 50" nextHref="/people?page=2&color=tenure" keep={["color"]} />);
    expect(html).toContain('href="/people?page=2&amp;color=tenure"');
    expect(html).toContain('rel="next"');
  });
});
