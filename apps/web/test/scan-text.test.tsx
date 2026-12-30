// Decision 0103: a version read by OCR from a scan says so above its text, and no step with a
// scan on either side is compared. Pure renders, no database.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

// The From and To menus use the page's router (CompareForm, K-207); the tests render outside one.
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace: () => {}, push: () => {}, refresh: () => {} }) }));
import { BillText } from "@/components/BillText";
import { VersionDiff } from "@/components/VersionDiff";
import { VersionPath, stepLabel } from "@/components/VersionPath";
import { scanStep, type Version } from "@/lib/data/versions";

const v = (id: string, fromScan = false): Version => ({
  id,
  label: id.toUpperCase(),
  note: null,
  versionDate: null,
  url: `https://example.test/${id}.pdf`,
  pageCount: 1,
  hasText: true,
  fromScan,
});
const a = v("a");
const b = v("b", true);
const c = v("c");
const versions = [a, b, c];

describe("a version read from a scan", () => {
  it("says above its text that OCR read it, with the official text", () => {
    const html = renderToStaticMarkup(
      <BillText
        versions={versions}
        version={b}
        text={{ sections: [{ ordinal: 1, heading: "Text", body: "Dear Mr. Hurley:" }], shownChars: 16, totalChars: 16 } as never}
      />,
    );
    expect(html).toContain("This text was read from a scanned image by OCR and may contain misread characters.");
    expect(html).toContain('see: <a href="https://example.test/b.pdf">Official text</a>');
  });

  it("says nothing of OCR for a version with its own text", () => {
    const html = renderToStaticMarkup(
      <BillText
        versions={versions}
        version={a}
        text={{ sections: [{ ordinal: 1, heading: "Text", body: "Sec. 1." }], shownChars: 7, totalChars: 7 } as never}
      />,
    );
    expect(html).not.toContain("OCR");
  });

  it("is never compared, on either side of the step", () => {
    expect(scanStep([a, b])).toBe(true);
    expect(scanStep([b, c])).toBe(true);
    expect(scanStep([a, c])).toBe(false);
    const html = renderToStaticMarkup(
      <VersionDiff href="/t" versions={versions} pair={[a, b]} diff={null} summaries={[]} queued />,
    );
    expect(html).toContain(
      "No word-by-word comparison or summary is available between A and B because B was read from a scan by OCR.",
    );
    expect(html).not.toContain("Comparing A to B");
  });

  it("marks its steps in the list of versions as not compared, with no link", () => {
    expect(stepLabel(undefined, true)).toBe("Not compared (scan)");
    const html = renderToStaticMarkup(
      <VersionPath
        href="/t"
        versions={versions}
        shown={a}
        pair={null}
        steps={[]}
        keep={{ version: null, from: null, to: null }}
      />,
    );
    expect(html.match(/Not compared \(scan\)/g)).toHaveLength(2);
    expect(html).not.toContain("from=a&amp;to=b");
  });
});
