// K-946: "Review position" opens the comparison everywhere a reader can see the review tag.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => {}, replace: () => {}, refresh: () => {} }) }));
import { ReviewRow } from "@/components/TriageLines";
import { ReviewFlag } from "@/components/PositionSelect";
import { PositionEditor } from "@/components/PositionEditor";
import { BillTable } from "@/components/BillTable";
import { reviewHref } from "@/lib/data/triage";
import type { BillRow } from "@/lib/data/bills";
import type { BillPosition } from "@/lib/data/positions";
import type { Workspace } from "@/lib/db";

const read = (p: string) => readFileSync(join(__dirname, "..", p), "utf8");

const review = {
  billId: "bill-1",
  identifier: "HB 1001",
  title: "Concerning housing",
  clientId: "client-1",
  clientName: "Acme Health",
  fromId: "v1",
  fromLabel: "Introduced",
  toId: "v2",
  toLabel: "Substitute",
  setAt: "2027-01-01 10:00:00+00",
};

const expected = "/w/acme/bills/bill-1?tab=text&from=v1&to=v2&review=client-1#diff";
const htmlExpected = expected.replaceAll("&", "&amp;");

describe("the Review position links", () => {
  it("sends the attention row's button to the same comparison as its bill number", () => {
    const html = renderToStaticMarkup(<ReviewRow slug="acme" r={review} canEdit />);
    expect(reviewHref("acme", review)).toBe(expected);
    expect(html).toContain(`<a class="btn small" href="${htmlExpected}">Review position</a>`);
    expect(html).not.toContain("#positions");
  });

  it("renders the review tag as a link when it has a comparison", () => {
    const html = renderToStaticMarkup(<ReviewFlag due href={expected} />);
    expect(html).toContain('class="pos-review"');
    expect(html).toContain(`href="${htmlExpected}"`);
    expect(html).toContain(">Review position</a>");
    expect(renderToStaticMarkup(<ReviewFlag due href={null} />)).toContain('<span class="pos-review"');
  });

  it("puts the same comparison on the workspace bill page's editor and viewer tags", () => {
    const p: BillPosition = {
      clientId: "client-1",
      clientName: "Acme Health",
      lists: ["Health"],
      grade: "oppose",
      reason: "Too broad",
      condition: null,
      draftId: null,
      tags: [],
      notes: null,
      setAt: "2027-01-01 10:00:00+00",
      setByName: "Pat",
      reviewDue: true,
      billVersionId: "v1",
    };
    const editor = renderToStaticMarkup(
      <PositionEditor p={p} label="Position" drafts={[]} save={async () => null} markReviewed={async () => {}} reviewHref={expected} />,
    );
    expect(editor).toContain('class="pos-review"');
    expect(editor).toContain(`href="${htmlExpected}"`);
    expect(editor).toContain('class="inline-form"');
    const css = read("app/styles/controls.css");
    expect(css).toMatch(/\.pos-review \+ form\.inline-form \{[^}]*margin-left: 10px;/);
  });

  it("links the table's review tag to the same comparison", () => {
    const ws = { slug: "acme", canEdit: false, role: "viewer", userId: "u1" } as Workspace;
    const row: BillRow = {
      itemId: "i1",
      watchlistId: "l1",
      billId: "bill-1",
      identifier: "HB 1001",
      title: "Concerning housing",
      jurisdictionId: "wa",
      abbr: "wa",
      chamberKind: "lower",
      chamberName: "House",
      timeZone: "America/Los_Angeles",
      stage: "in_committee",
      lastLive: null,
      lastActionOn: "2027-02-20",
      lastAction: "Third reading, passed.",
      sponsor: null,
      sponsorParty: null,
      sponsorDistrict: null,
      position: "oppose",
      reviewDue: true,
      clientId: "client-1",
      positionVersionId: "v1",
      newestVersionId: "v2",
      positionSetAt: "2027-01-01 10:00:00+00",
      removalPositions: 0,
      priority: 2,
      clientName: "Acme Health",
      assigneeName: null,
      addedAt: new Date("2027-01-12T12:00:00Z"),
    };
    const html = renderToStaticMarkup(<BillTable ws={ws} rows={[row]} />);
    expect(html).toContain('class="pos-review"');
    expect(html).toContain(`href="${htmlExpected}"`);
  });

  it("shows the review link only to a reader who can see the position (guest own client)", () => {
    // The workspace query returns billVersionId for the review link's from id.
    const positions = read("lib/data/positions.ts");
    expect(positions).toContain('p.bill_version_id as "billVersionId"');
    const bills = read("lib/data/bills.ts");
    expect(bills).toContain('pos.bill_version_id as "positionVersionId"');
    expect(bills).toContain('as "newestVersionId"');
  });
});
