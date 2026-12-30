// K-946: Copy citation escapes a raw space in an official source address, and never double-encodes
// an address that already carries its escapes.
import { describe, expect, it } from "vitest";
import { citationSourceUrl, formatCitation } from "@/components/CopyCitationButton";

const base = {
  jurisdiction: "New Jersey",
  session: "2025-2026",
  label: "S 5998",
  title: "Concerning session laws",
  url: "https://kestrel.example/bills/nj/2025-2026/s-5998",
};
const raw = "https://www.njleg.state.nj.us/2025/Bills/PL26/5998-S.SL.pdf";
const spaced = "https://www.njleg.state.nj.us/2025/Session Laws/Senate/5998-S.SL.pdf";
const encoded = "https://www.njleg.state.nj.us/2025/Session%20Laws/Senate/5998-S.SL.pdf";

describe("the citation's official source address", () => {
  it("percent-encodes a raw space in the plain and HTML forms", () => {
    const { text, html } = formatCitation({ ...base, source: spaced });
    expect(text).toContain(`Official source: ${encoded}.`);
    expect(html).toContain(`href="${encoded}"`);
    expect(html).toContain(`>${encoded}</a>`);
    expect(text).not.toContain("Session Laws");
    expect(html).not.toContain("Session Laws");
  });

  it("does not double-encode an address that is already encoded", () => {
    expect(citationSourceUrl(encoded)).toBe(encoded);
    const { text, html } = formatCitation({ ...base, source: encoded });
    expect(text).toContain(encoded);
    expect(text).not.toContain("%2520");
    expect(html).toContain(`href="${encoded}"`);
    expect(html).not.toContain("%2520");
  });

  it("leaves an ordinary address unchanged", () => {
    expect(citationSourceUrl(raw)).toBe(raw);
  });
});
