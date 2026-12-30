// K-599 (W3, W7, W8, W9, W10): the workspace table sends a sponsor-name click to the person, hides
// an empty Client column, keeps the party suffix whole, the home shows the seen bar and three
// recent cards, and a view switch keeps its scroll position.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { Workspace } from "@/lib/db";
import type { ViewedBill } from "@/lib/data/views";
import { BillTable } from "@/components/BillTable";
import { Board } from "@/components/Board";
import { RecentStrip } from "@/components/RecentStrip";
import { SeenBar } from "@/components/SeenBar";
import { panelPath } from "@/lib/panel";

const ws = { slug: "acme", canEdit: false } as Workspace;
const PERSON = "3f0c1a52-7d4e-4b8a-9a51-2f1c6e0b9d11";
const baseRow = {
  itemId: "i1",
  watchlistId: "l1",
  billId: "b1",
  identifier: "HB 1234",
  title: "Concerning ferries",
  jurisdictionId: "wa",
  abbr: "wa",
  chamberKind: "lower",
  chamberName: "House",
  timeZone: "America/Los_Angeles",
  stage: "in_committee" as const,
  lastLive: null,
  lastActionOn: "2027-02-20",
  lastAction: "Third reading, passed.",
  sponsor: "Jack Daniels",
  sponsorId: PERSON,
  sponsorParty: "Republican",
  sponsorDistrict: "32",
  position: "monitor" as const,
  reviewDue: false,
  positionSetAt: null,
  removalPositions: 0,
  priority: 0,
  clientName: null,
  assigneeName: null,
  addedAt: new Date("2027-01-12T12:00:00Z"),
};

describe("the workspace bill table (W3, W9)", () => {
  it("keeps the sponsor's name and party suffix in one link to the person", () => {
    const html = renderToStaticMarkup(<BillTable ws={ws} rows={[baseRow]} />);
    expect(html).toContain(
      `<a class="person-link" href="/people/${PERSON}">Jack Daniels<span class="rep party-suffix"> R-32</span></a>`,
    );
    // The row still opens its bill, but the sponsor link's own href wins for a click on the name.
    expect(html).toContain('data-row-href="/w/acme/bills/b1"');
    expect(panelPath(`/people/${PERSON}`, "https://kestrel.test")).toBe(`/people/${PERSON}`);
    expect(panelPath(`/people/${PERSON}`, "https://kestrel.test")).not.toBe("/w/acme/bills/b1");
  });

  it("hides the Client column when no bill has a client, and shows it when one does", () => {
    const empty = renderToStaticMarkup(<BillTable ws={ws} rows={[baseRow]} />);
    expect(empty).not.toContain('<th class="col-client">Client</th>');
    const withClient = renderToStaticMarkup(<BillTable ws={ws} rows={[{ ...baseRow, clientName: "Acme Nurses" }]} />);
    expect(withClient).toContain('<th class="col-client">Client</th>');
    // K-1046: the name is in a span that ends in an ellipsis, with the whole name in its tooltip.
    expect(withClient).toContain('<td class="col-client"><span class="client-name" title="Acme Nurses">Acme Nurses</span></td>');
  });

  it("lets a card title use two lines and puts the position under it", () => {
    const html = renderToStaticMarkup(<Board rows={[baseRow]} slug="acme" density="compact" />);
    expect(html).toContain(`<div class="card-title" title="Concerning ferries">Concerning ferries</div>`);
    expect(html).toContain('<div class="t1 card-pos">');
    const css = readFileSync(join(__dirname, "..", "app", "styles", "workspace.css"), "utf8");
    expect(css).toMatch(/\.board\.compact \.card-title \{[^}]*-webkit-line-clamp: 2;/);
  });
});

describe("the workspace home's seen bar and recent strip (W7)", () => {
  it("renders the seen bar with Mark all as seen when there is new activity", () => {
    const html = renderToStaticMarkup(
      <SeenBar slug="acme" kind="workspace" targetId="w1" back="/w/acme" bills={null} events={2} />,
    );
    expect(html).toContain("2 new actions since you last looked");
    expect(html).toContain(">Mark all as seen</button>");
    const home = readFileSync(join(__dirname, "..", "app", "w", "[ws]", "(home)", "page.tsx"), "utf8");
    expect(home).toContain("<SeenBar");
    expect(home).toContain("events={fresh.events}");
  });

  it("shows at most three cards in one row", () => {
    const row = (n: number): ViewedBill =>
      ({
        billId: `b${n}`,
        identifier: `HB ${n}`,
        title: `Bill ${n}`,
        jurisdictionId: "wa",
        abbr: "wa",
        timeZone: "America/Los_Angeles",
        stage: "in_committee",
        lastViewedAt: new Date("2026-11-30T21:20:00Z"),
        newSince: 0,
      }) as ViewedBill;
    const html = renderToStaticMarkup(<RecentStrip slug="acme" rows={[row(1), row(2), row(3), row(4)]} />);
    expect(html.match(/class="recent-card"/g)).toHaveLength(3);
    expect(html).not.toContain("HB 4");
  });
});

describe("the view switch keeps the scroll position (W8)", () => {
  it("goes through NavArea with scroll false", () => {
    const src = readFileSync(join(__dirname, "..", "components", "FolderToolbar.tsx"), "utf8");
    expect(src).toContain("<NavArea");
    expect(src.match(/scroll=\{false\}/g)?.length ?? 0).toBeGreaterThanOrEqual(2);
    const segmented = readFileSync(join(__dirname, "..", "components", "Segmented.tsx"), "utf8");
    expect(segmented).toContain('scroll={onNavigate ? false : scroll}');
  });
});
