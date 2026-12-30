// K-466 (decision 0519): a report's PDF opens in the browser, with a separate Download action.
// Word and CSV files stay download-only: no viewer outside Kestrel may see a client's file.
// The serving route's access rules are tested in k16-reports.test.ts; the auth sweep finds the
// viewer page and the inline route on its own (test/auth-sweep.test.ts).
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { RunList } from "@/components/RunList";
import { ReportViewer } from "@/components/ReportViewer";
import type { RunRow } from "@/lib/data/reports";

const at = new Date("2026-12-02T21:58:00Z");

function run(id: string, format: RunRow["format"], ready = true): RunRow {
  return {
    id,
    reportId: "r",
    status: ready ? "done" : "queued",
    createdAt: at,
    finishedAt: ready ? at : null,
    scheduledFor: null,
    renderMs: null,
    lastError: null,
    format,
    ready,
  };
}

const RUN = "11111111-2222-3333-4444-555555555555";

describe("report file links", () => {
  it("opens a PDF in the viewer and keeps a separate Download", () => {
    const html = renderToStaticMarkup(<RunList slug="acme" runs={[run(RUN, "pdf")]} />);
    expect(html).toContain(`href="/w/acme/reports/runs/${RUN}"`);
    expect(html).toMatch(/>PDF file, Dec 2, 2026, 1:58 PM PST<\/a>/);
    expect(html).toMatch(new RegExp(`<a href="/w/acme/reports/runs/${RUN}/file" download="">Download</a>`));
  });

  it("gives Word and CSV files a label and a Download", () => {
    for (const format of ["docx", "csv"] as const) {
      const html = renderToStaticMarkup(<RunList slug="acme" runs={[run(RUN, format)]} />);
      expect(html).not.toContain(`href="/w/acme/reports/runs/${RUN}"`);
      expect(html).toContain(`href="/w/acme/reports/runs/${RUN}/file" download=""`);
      // K-600 (audit W18): every file reads the same way, its label then Download.
      expect(html).toContain(">Download</a>");
    }
  });

  it("links nothing until the file is ready", () => {
    const html = renderToStaticMarkup(<RunList slug="acme" runs={[run(RUN, "pdf", false)]} />);
    expect(html).not.toContain("<a ");
    expect(html).toContain("Waiting");
  });
});

describe("report viewer", () => {
  const html = renderToStaticMarkup(<ReportViewer slug="acme" runId={RUN} name="Tenants weekly" at={at} />);

  it("embeds the PDF from the authorized inline route, full width", () => {
    expect(html).toMatch(new RegExp(`<iframe[^>]*src="/w/acme/reports/runs/${RUN}/inline"`));
    expect(html).toContain('class="pdf-frame"');
    expect(html).toContain('title="Tenants weekly, PDF file"');
  });

  it("offers Download, a new tab, and the way back", () => {
    expect(html).toMatch(new RegExp(`<a class="btn primary" href="/w/acme/reports/runs/${RUN}/file" download="">Download</a>`));
    expect(html).toMatch(new RegExp(`href="/w/acme/reports/runs/${RUN}/inline" target="_blank" rel="noopener"`));
    expect(html).toContain('href="/w/acme/reports"');
  });

  it("names the report and when its file was made", () => {
    expect(html).toContain("Tenants weekly");
    expect(html).toContain("Dec 2, 2026, 1:58 PM PST");
  });

  it("gives phones the whole file in its own tab, not a one-page frame", () => {
    // iOS Safari draws only a PDF's first page in a frame, so narrow and touch screens get a link.
    expect(html).toContain('class="pdf-phone"');
    expect(html).toMatch(new RegExp(`<a class="btn primary" href="/w/acme/reports/runs/${RUN}/inline"[^>]*>Open the PDF</a>`));
  });
});
