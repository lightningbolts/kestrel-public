// K-917 (decision 0818): the caught-up seen bar keeps unread activity, outstanding work, and
// deadlines apart, never in yellow, and links every count; the diff's review banner offers Mark
// position reviewed as a plain form; the alert settings carry the coverage panel.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { SeenBar } from "@/components/SeenBar";
import { ReviewBanner, VersionDiff } from "@/components/VersionDiff";
import type { Triage } from "@/lib/data/triage";

const asOf = new Date("2027-02-10T18:00:00Z");
const review = (billId: string, clientId: string | null, name: string | null) => ({
  billId,
  identifier: billId.toUpperCase(),
  clientId,
  clientName: name,
  fromId: `${billId}-v1`,
  fromLabel: "Original",
  toId: `${billId}-v2`,
  toLabel: "SHB",
  setAt: "2027-02-01 10:00:00+00",
});
const near = (billId: string, days: number) => ({
  billId,
  identifier: billId.toUpperCase(),
  on: "2027-02-12",
  label: "Last day to pass bills out of the house of origin",
  chamberName: "House",
  exemptNote: null,
  daysLeft: days,
});

const triage = (t: Partial<Triage> = {}): Triage => ({ reviews: [], near: [], missed: [], hearing: null, asOf, ...t });
const bar = (t: Triage | undefined, events = 0) =>
  renderToStaticMarkup(<SeenBar slug="acme" kind="workspace" targetId="w1" back="/w/acme" bills={null} events={events} triage={t} />);

describe("the caught-up seen bar", () => {
  it("keeps the old line when no triage is given", () => {
    expect(bar(undefined)).toBe("");
    const html = renderToStaticMarkup(<SeenBar slug="acme" kind="list" targetId="l1" back="/w/acme" bills={4} events={0} />);
    expect(html).toContain("4 bills, nothing new since you last looked.");
  });

  it("says nothing is new, then work and deadlines, with no yellow", () => {
    const html = bar(
      triage({
        reviews: [review("hb1", null, null), review("hb1", "c1", "Acme Health"), review("hb2", "c1", "Acme Health")],
        near: [near("hb3", 2), near("hb4", 1)],
        hearing: {
          hearingId: "h1",
          startsAt: new Date("2027-02-16T21:30:00Z"),
          timeZone: "America/Los_Angeles",
          committeeName: "Finance",
          chamberName: "House",
          billId: "hb5",
          identifier: "HB 1427",
        },
      }),
    );
    expect(html).not.toContain('class="hl"');
    expect(html).not.toContain("Mark all as seen");
    expect(html).toContain("No new activity.");
    expect(html).toContain('href="#attention-review">3 positions need review on 2 bills</a>');
    expect(html).toContain('href="#attention-cutoffs">2 bills near a cutoff</a>');
    expect(html).toContain("Next hearing: ");
    expect(html).toContain('href="/w/acme/bills/hb5">Tue, Feb 16, 1:30 PM PST, House Finance (HB 1427)</a>');
    // Each stale holder links to its own exact comparison.
    expect(html).toContain('href="/w/acme/bills/hb1?tab=text&amp;from=hb1-v1&amp;to=hb1-v2&amp;review=c1#diff"');
    expect(html).toContain('href="/w/acme/bills/hb1?tab=text&amp;from=hb1-v1&amp;to=hb1-v2&amp;review=workspace#diff"');
    // Days left in --warn, and the as-of line.
    expect(html).toContain('<span class="warn-text">2 days</span>');
    expect(html).toMatch(/As of .*2027/);
    expect(html).toContain("<details");
  });

  it("links a single item straight to its bill and drops the list", () => {
    const html = bar(triage({ reviews: [review("hb1", "c1", "Acme")], missed: [{ ...near("hb2", -3), exemptNote: "Budget bills are exempt." }] }));
    expect(html).toContain('href="/w/acme/bills/hb1?tab=text&amp;from=hb1-v1&amp;to=hb1-v2&amp;review=c1#diff">1 position needs review</a>');
    expect(html).toContain('href="/w/acme/bills/hb2">1 bill past a cutoff</a>');
    expect(html).not.toContain("<details");
  });

  it("shows a single cutoff's deadline, exemption note, and source in the open", () => {
    const single = { ...near("hb3", 2), exemptNote: "Budget bills are exempt." };
    const ahead = bar(triage({ near: [single] }));
    expect(ahead).toContain('href="/w/acme/bills/hb3">1 bill near a cutoff</a>');
    expect(ahead).toContain("Last day to pass bills out of the house of origin, by Friday, February 12 (");
    expect(ahead).toContain('<span class="warn-text">2 days</span>');
    expect(ahead).toContain("Budget bills are exempt.");
    expect(ahead).toMatch(/<p class="source">As of .*2027/);
    expect(ahead).not.toContain("<details");
    const past = bar(triage({ missed: [{ ...single, daysLeft: -3 }] }));
    expect(past).toContain("Likely dead under the February 12 cutoff (Last day to pass bills out of the house of origin).");
    expect(past).toContain("Budget bills are exempt.");
    expect(past).toContain('<p class="source">');
    // Beside a list of reviews, the one cutoff stays in the open and the source is said once.
    const both = bar(triage({ near: [single], reviews: [review("hb1", null, null), review("hb2", null, null)] }));
    expect(both.indexOf("by Friday, February 12")).toBeLessThan(both.indexOf("<details"));
    expect(both.match(/class="source"/g)).toHaveLength(1);
  });

  it("links a list past 50 rows to all of it", () => {
    const many = <T,>(n: number, f: (i: number) => T) => Array.from({ length: n }, (_, i) => f(i));
    const html = bar(
      triage({
        reviews: many(51, (i) => review(`r${i}`, null, null)),
        near: many(52, (i) => near(`n${i}`, 1)),
        missed: many(50, (i) => near(`m${i}`, -1)),
      }),
    );
    expect(html).toContain('href="/w/acme/attention?show=reviews">See all 51 positions to review</a>');
    expect(html).toContain('href="/w/acme/attention?show=near">See all 52 bills near a cutoff</a>');
    expect(html).not.toContain("show=missed");
  });

  it("says plainly when nothing needs attention", () => {
    const html = bar(triage());
    expect(html).toContain("No new activity. No positions to review, no cutoff within 3 days, and no hearing ahead.");
    expect(html).not.toContain('class="hl"');
  });

  it("still shows new activity in yellow when there is some", () => {
    const html = bar(triage({ reviews: [review("hb1", null, null)] }), 3);
    expect(html).toContain('<span class="hl">3 new actions since you last looked</span>');
    expect(html).not.toContain("need review");
  });

  it("writes the missed-cutoff phrasing with the exemption note muted", () => {
    const html = bar(triage({ missed: [{ ...near("hb2", -3), exemptNote: "Budget bills are exempt." }, { ...near("hb3", -3), on: "2027-02-14" }] }));
    expect(html).toContain("Likely dead under the February 14 cutoff");
    expect(html).toContain('<span class="note"> Budget bills are exempt.</span>');
  });
});

describe("the review banner over the diff", () => {
  const markReviewed = async () => undefined;

  it("names the version the position was set on and posts Mark position reviewed", () => {
    const html = renderToStaticMarkup(
      <ReviewBanner review={{ fromVersion: "SHB", holder: "Acme Health", markReviewed, expectedUpdatedAt: "2027-02-01 10:00:00+00" }} />,
    );
    expect(html).toContain("Reviewing position set on SHB for Acme Health.");
    expect(html).toContain('<input type="hidden" name="expectedUpdatedAt" value="2027-02-01 10:00:00+00"/>');
    expect(html).toContain('<button class="btn small" type="submit">Mark position reviewed</button>');
    expect(html).toMatch(/<form[^>]*>/);
    expect(html).not.toContain('class="hl"');
  });

  it("offers no button to a reader who cannot edit", () => {
    const html = renderToStaticMarkup(<ReviewBanner review={{ fromVersion: "SHB", holder: "Acme Health", markReviewed: null }} />);
    expect(html).toContain("Reviewing position set on SHB for Acme Health.");
    expect(html).toContain("A workspace editor can mark it reviewed.");
    expect(html).not.toMatch(/<form|<button/);
  });

  it("rides on VersionDiff only when asked", () => {
    const base = { href: "/w/acme/bills/b1", versions: [], pair: null, diff: null, summaries: [] };
    expect(renderToStaticMarkup(<VersionDiff {...base} />)).not.toContain("Reviewing position");
    const html = renderToStaticMarkup(<VersionDiff {...base} reviewPosition={{ fromVersion: "Original", markReviewed }} />);
    expect(html).toContain("Reviewing position set on Original.");
  });
});

describe("the alert settings' coverage panel", () => {
  const page = readFileSync(join(__dirname, "..", "app", "w", "[ws]", "settings", "alerts", "page.tsx"), "utf8");
  const lists = readFileSync(join(__dirname, "..", "app", "w", "[ws]", "alerts", "coverage", "page.tsx"), "utf8");
  const history = readFileSync(join(__dirname, "..", "app", "w", "[ws]", "alerts", "page.tsx"), "utf8");

  it("shows the three figures as GET links with an as-of line, and Resume forms on the lists", () => {
    expect(page).toContain('"uncovered tracked bill"');
    expect(page).toContain('"paused rule"');
    expect(page).toContain('"recent delivery issue"');
    expect(page).toContain("href={coverageHref(ws.slug, show)}");
    for (const p of [page, lists]) expect(p).toContain("<CoverageSource asOf={coverage.asOf} />");
    expect(lists).toContain("<Resume row={r} />");
    expect(history).toContain("#coverage`}>Coverage and delivery</Link>");
  });

  it("adds no stylesheet", () => {
    expect(page).not.toMatch(/import ["'][^"']*\.css["']/);
  });
});
