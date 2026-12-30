// UI test 2026-11-25 (K-87): the topic Trend table leaves out rows with nothing to show (F-28,
// design spec section 10); Movers keeps position colors and drops a change that rounds to 0
// points (N-07, AGENTS.md section 8); the dashboards table names the session its figures come
// from, not "this session" (F-25).
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { TopicsPanel } from "@/components/DashboardPanels";
import { MoversTable } from "@/components/InsightMovers";
import { COLUMNS } from "@/components/NationalMap";
import type { Figure, Panel } from "@/lib/data/dashboards";
import { topMovers, type MoverRow } from "@/lib/data/insights";

function fig(grp: string, label: string, measure: Figure["measure"], value: number): Figure {
  return { id: `${grp}-${measure}`, chamberId: null, grp, label, measure, value, kind: "bills", ord: 0 };
}

function topics(figures: Figure[], priorSession: string | null): Panel {
  return {
    scope: "wa",
    panel: "topics",
    jurisdictionId: "ocd-jurisdiction/country:us/state:wa/government",
    sessionId: "s1",
    sessionName: "2025-2026 Regular Session",
    sessionIdentifier: "2025-2026",
    timeZone: "America/Los_Angeles",
    computedAt: new Date("2026-11-25T18:00:00Z"),
    sources: [{ adapter: "wa-wslws", asOf: "2026-11-25T17:57:00Z" }],
    facts: { priorSession, priorThrough: null },
    figures,
  };
}

describe("topic Trend table", () => {
  it("leaves out a topic with no change and nothing acted on this week", () => {
    const html = renderToStaticMarkup(
      <TopicsPanel
        chambers={[]}
        panel={topics(
          [
            fig("education", "Education", "bills", 40),
            fig("education", "Education", "acted_7d", 3),
            fig("health", "Health care", "bills", 25),
            fig("health", "Health care", "acted_7d", 0),
          ],
          null,
        )}
      />,
    );
    const trend = html.slice(html.indexOf("data-topic-trend"));
    expect(trend).toContain("Education");
    expect(trend).not.toContain("Health care");
  });

  it("shows no Trend table when no topic has anything to show", () => {
    const html = renderToStaticMarkup(
      <TopicsPanel
        chambers={[]}
        panel={topics([fig("health", "Health care", "bills", 25), fig("health", "Health care", "acted_7d", 0)], null)}
      />,
    );
    expect(html).not.toContain("data-topic-trend");
    expect(html).not.toContain(">Trend<");
    expect(html).toContain("No comparable earlier session is recorded, so no change is shown.");
  });

  it("leaves out a topic whose stored change rounds to 0 points and that had no activity", () => {
    const html = renderToStaticMarkup(
      <TopicsPanel
        chambers={[]}
        panel={topics(
          [
            fig("education", "Education", "bills", 40),
            fig("education", "Education", "share_change", 0),
            fig("education", "Education", "acted_7d", 0),
            fig("health", "Health care", "bills", 25),
            fig("health", "Health care", "share_change", 0.02),
            fig("health", "Health care", "acted_7d", 0),
          ],
          "2023-2024 Regular Session",
        )}
      />,
    );
    expect(html).not.toContain("data-topic-trend");
    expect(html).toContain("2023-2024 Regular Session");
  });

  it("keeps a topic whose share changed", () => {
    const html = renderToStaticMarkup(
      <TopicsPanel
        chambers={[]}
        panel={topics(
          [
            fig("health", "Health care", "bills", 25),
            fig("health", "Health care", "share_change", 1.2),
            fig("health", "Health care", "acted_7d", 0),
          ],
          "2023-2024 Regular Session",
        )}
      />,
    );
    expect(html.slice(html.indexOf("data-topic-trend"))).toContain("Health care");
  });
});

function mover(id: string, position: string, change: number): MoverRow {
  return { bill_id: id, identifier: `HB ${id}`, title: `Bill ${id}`, position, value: 0.5, change, as_of: "2027-02-20" };
}

describe("Movers", () => {
  it("drops a change that rounds to 0 points and keeps the largest first", () => {
    const got = topMovers([mover("1", "support", 0.004), mover("2", "oppose", -0.12), mover("3", "support", 0.05)]);
    expect(got.map((m) => m.bill_id)).toEqual(["2", "3"]);
    expect(topMovers([mover("4", "support", -0.004)])).toEqual([]);
  });

  it("colors each position: navy support, amber oppose", () => {
    const html = renderToStaticMarkup(
      <MoversTable movers={[mover("2", "oppose", -0.12), mover("3", "support", 0.05)]} base="/w/firm" />,
    );
    // K-88: each mark is a swatch (pos-mark) and the grade's word (decision 0141).
    expect(html).toContain('<span class="pos-mark pos-oppose">Oppose</span>');
    expect(html).toContain('<span class="pos-mark pos-support">Support</span>');
    expect(html).toContain("Down 12 points");
    expect(html).toContain("Up 5 points");
    expect(html).not.toContain(" 0 points");
  });
});

describe("dashboards table", () => {
  it("does not call the listed session this session", () => {
    expect(COLUMNS.map((c) => c.label)).not.toContain("Bills this session");
    expect(COLUMNS.find((c) => c.key === "introduced")?.label).toBe("Bills");
  });
});
