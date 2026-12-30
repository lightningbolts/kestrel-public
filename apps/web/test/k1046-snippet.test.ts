// K-1046 Part B3: a chat search excerpt starts at a word and shows the matched word in its two lines.
import { describe, expect, it } from "vitest";
import { plainSnippet, SNIPPET_LEAD } from "@/lib/assistant/client/history";

// What the server sends: up to 40 characters before the first match and 99 in all (searchThreads).
const server = (body: string, q: string) => {
  const at = body.toLowerCase().indexOf(q.toLowerCase());
  return (at > 40 ? "…" : "") + body.slice(Math.max(0, at - 40), Math.max(0, at - 40) + 99);
};

describe("chat search excerpts", () => {
  const bodies = [
    "The committee heard public testimony on the Washington housing levy and the capital budget.",
    "Representatives from the Association of Washington Cities testified against the transportation package",
    "See [HB 1110](/bills/wa/2025-2026/hb-1110) and its companion in the Senate about middle housing near transit.",
    "- Jurisdiction: Washington (wa)\n- Session: 2025-2026\n- Topic: residential tenancies and housing",
    `${"word ".repeat(30)}the housing levy passed the House ${"after ".repeat(30)}`,
  ];
  for (const body of bodies)
    for (const q of ["housing", "Washington", "transit", "the"])
      if (body.toLowerCase().includes(q.toLowerCase()))
        it(`starts at a word near "${q}" in "${body.slice(0, 30)}"`, () => {
          const s = plainSnippet(server(body, q), q)!;
          const text = s.replace(/^…/, "");
          const at = text.toLowerCase().indexOf(q.toLowerCase());
          expect(at, s).toBeGreaterThanOrEqual(0);
          // The matched word starts within one short line of the excerpt's start.
          const word = text.lastIndexOf(" ", at - 1) + 1;
          expect(word, s).toBeLessThanOrEqual(SNIPPET_LEAD);
          // The excerpt opens on a whole word: the source has a space (or its start) just before it.
          const plain = body.replace(/\[([^\]]+)\]\([^)]*\)/g, "$1").replace(/\n- /g, " · ").replace(/^- /, "");
          const first = text.split(" ")[0]!;
          const pos = plain.indexOf(text.slice(0, Math.min(text.length, 20)));
          expect(pos, `${s} | ${first}`).toBeGreaterThanOrEqual(0);
          expect(pos === 0 || /[\s·]/.test(plain[pos - 1]!), s).toBe(true);
        });

  it("starts at the match when it sits inside a word the cut opened", () => {
    expect(plainSnippet(`…${"x".repeat(40)}Washington passed`, "Washington")).toBe("…Washington passed");
  });

  it("keeps an excerpt whose match is already near its start", () => {
    expect(plainSnippet("…ys in the Washington House of Representatives", "Washington")).toBe("…in the Washington House of Representatives");
    expect(plainSnippet("Washington passed", "washington")).toBe("Washington passed");
  });
});
