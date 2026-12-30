// K-1239 (decision 1006): unified ShareButton, UTM attribution, beacon metrics, and content page wiring.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ShareButton } from "@/components/ShareButton";
import {
  SHARE_CONTENT_TYPES,
  SHARE_PLATFORMS,
  SHARE_UTM_SOURCE,
  buildShareUrl,
  formatShareText,
  parseShareMetricPayload,
  recordShareMetric,
  type ShareTarget,
} from "@/lib/share";

const mockQuery = vi.fn(async () => ({ rows: [] }));
vi.mock("@/lib/db", () => ({
  asUser: vi.fn(async (_userId: string | null, fn: (db: unknown, client: { query: typeof mockQuery }) => Promise<unknown>) =>
    fn(null, { query: mockQuery }),
  ),
}));

const sampleBill: ShareTarget = {
  type: "bill",
  id: "00000000-0000-7000-8000-0000000000b1",
  url: "/bills/wa/2025-2026/hb-1427",
  title: "Concerning clean energy permitting",
  identifier: "HB 1427",
  jurisdiction: "Washington",
};

const CONTENT_PAGES = [
  "app/(public)/bills/[state]/[session]/[id]/page.tsx",
  "app/(public)/bills/[state]/[session]/[id]/text/page.tsx",
  "app/(public)/votes/[id]/page.tsx",
  "app/(public)/people/[id]/page.tsx",
  "app/(public)/committees/[id]/page.tsx",
  "app/(public)/executive-orders/[state]/[number]/page.tsx",
  "app/(public)/law/[state]/[cite]/page.tsx",
  "app/(public)/rules/[state]/[cite]/page.tsx",
  "app/(public)/rules/agencies/[id]/page.tsx",
  "app/(public)/rules/filings/[id]/page.tsx",
  "app/(public)/lobbying/orgs/[id]/page.tsx",
  "app/(public)/lobbying/lobbyists/[id]/page.tsx",
  "app/(public)/dashboards/[scope]/page.tsx",
  "app/(public)/dashboards/districts/[map]/page.tsx",
  "app/(public)/dashboards/figures/[id]/page.tsx",
  "app/(public)/dashboards/topics/page.tsx",
] as const;

afterEach(() => {
  vi.clearAllMocks();
  vi.unstubAllGlobals();
});

describe("K-1238: share URL attribution and copy", () => {
  it("attaches UTM attribution while preserving existing query parameters and hash", () => {
    const out = buildShareUrl("/dashboards/topics?q=housing#law", "topics", "x", "https://kestrel.click");
    const u = new URL(out);
    expect(u.origin).toBe("https://kestrel.click");
    expect(u.pathname).toBe("/dashboards/topics");
    expect(u.searchParams.get("q")).toBe("housing");
    expect(u.searchParams.get("utm_source")).toBe(SHARE_UTM_SOURCE);
    expect(u.searchParams.get("utm_medium")).toBe("x");
    expect(u.searchParams.get("utm_campaign")).toBe("topics");
    expect(u.hash).toBe("#law");
  });

  it("formats concise share text for every content type", () => {
    for (const type of SHARE_CONTENT_TYPES) {
      const text = formatShareText({
        type,
        id: "id-1",
        url: "/test",
        title: "Sample Record",
        identifier: "REC 1",
        jurisdiction: "Washington",
        subtitle: "Passed 58-39",
      });
      expect(text.length).toBeGreaterThan(5);
      expect(text).toContain("Sample Record");
    }
    expect(formatShareText(sampleBill)).toBe("Washington HB 1427: Concerning clean energy permitting");
  });

  it("builds valid share intent URLs for all social and email channels", () => {
    const url = buildShareUrl(sampleBill.url, sampleBill.type, "x", "https://kestrel.click");
    const text = formatShareText(sampleBill);
    expect(SHARE_PLATFORMS.map((p) => p.channel)).toEqual(["x", "bluesky", "linkedin", "facebook", "reddit", "email"]);
    for (const p of SHARE_PLATFORMS) {
      const built = p.buildUrl(url, text, sampleBill.title);
      expect(built).toContain(encodeURIComponent(url));
    }
  });

  it("validates metric payloads strictly", () => {
    expect(
      parseShareMetricPayload({
        contentType: "bill",
        contentId: "wa/hb-1427",
        channel: "copy_link",
        eventKind: "share",
      }),
    ).toEqual({
      contentType: "bill",
      contentId: "wa/hb-1427",
      channel: "copy_link",
      eventKind: "share",
    });
    expect(parseShareMetricPayload({ contentType: "unknown", contentId: "1", channel: "x", eventKind: "share" })).toBeNull();
    expect(parseShareMetricPayload({ contentType: "bill", contentId: "", channel: "x", eventKind: "share" })).toBeNull();
    expect(parseShareMetricPayload({ contentType: "bill", contentId: "a".repeat(201), channel: "x", eventKind: "share" })).toBeNull();
    expect(parseShareMetricPayload({ contentType: "bill", contentId: "1", channel: "tiktok", eventKind: "share" })).toBeNull();
    expect(parseShareMetricPayload({ contentType: "bill", contentId: "1", channel: "x", eventKind: "click" })).toBeNull();
  });
});

describe("K-1238: ShareButton markup, beacons, API route, and page coverage", () => {
  it("renders a themed trigger button with menu accessibility attributes", () => {
    const html = renderToStaticMarkup(<ShareButton target={sampleBill} />);
    expect(html).toContain('class="pick js-only"');
    expect(html).toContain('aria-haspopup="menu"');
    expect(html).toContain('aria-expanded="false"');
    expect(html).toContain("Share HB 1427, Concerning clean energy permitting");
    const smallHtml = renderToStaticMarkup(<ShareButton target={sampleBill} small />);
    expect(smallHtml).toContain('class="pick small js-only"');
    expect(smallHtml).toContain('class="btn small"');
  });

  it("dispatches share metrics via sendBeacon with fetch fallback", () => {
    const sendBeacon = vi.fn((_url: string, _data?: BodyInit) => true);
    vi.stubGlobal("window", {});
    vi.stubGlobal("navigator", { sendBeacon });
    recordShareMetric({ contentType: "bill", contentId: "b-1", channel: "copy_link", eventKind: "share" });
    expect(sendBeacon).toHaveBeenCalledTimes(1);
    expect(sendBeacon.mock.calls[0]![0]).toBe("/api/share");

    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => new Response(null, { status: 204 }));
    vi.stubGlobal("navigator", {});
    vi.stubGlobal("fetch", fetchMock);
    recordShareMetric({ contentType: "vote", contentId: "v-1", channel: "x", eventKind: "visit" });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0]![0]).toBe("/api/share");
  });

  it("handles POST /api/share validation and records valid metrics", async () => {
    const { POST } = await import("@/app/api/share/route");

    const badJson = await POST(new Request("http://localhost/api/share", { method: "POST", body: "not-json" }));
    expect(badJson.status).toBe(400);

    const badPayload = await POST(
      new Request("http://localhost/api/share", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ contentType: "invalid", contentId: "1", channel: "x", eventKind: "share" }),
      }),
    );
    expect(badPayload.status).toBe(400);
    expect(mockQuery).not.toHaveBeenCalled();

    const ok = await POST(
      new Request("http://localhost/api/share", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ contentType: "bill", contentId: "wa/hb-1427", channel: "bluesky", eventKind: "share" }),
      }),
    );
    expect(ok.status).toBe(204);
    expect(mockQuery).toHaveBeenCalledWith("select app.record_share_metric($1, $2, $3, $4)", [
      "bill",
      "wa/hb-1427",
      "bluesky",
      "share",
    ]);
  });

  it("wires ShareButton into every public content page", () => {
    const webDir = join(__dirname, "..");
    for (const rel of CONTENT_PAGES) {
      const src = readFileSync(join(webDir, rel), "utf8");
      expect(src, `${rel} should render ShareButton`).toContain("<ShareButton");
    }
  });
});
