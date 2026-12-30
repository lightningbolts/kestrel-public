// A legislator's roll call rows line up (K-428, decision 0486): every date starts at the same x,
// broke with party or not; the broke row keeps its 3 px mark in the gutter; a motion that only says
// "Passed" is not shown as a second result, and the roll call stays linked once.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { motionRepeatsResult, VoteRecord } from "@/components/VoteRecord";
import type { RecordRow, VoteRecord as Data } from "@/lib/data/voteRecord";
import { siteCss } from "./k377-css";

const session = { id: "0190f0aa-0000-7000-8000-000000000001", name: "136th General Assembly", rollCalls: 7 };

function row(over: Partial<RecordRow>): RecordRow {
  return {
    voteId: "v1",
    votedOn: "2026-12-02",
    motion: "Passed",
    motionKind: "passage",
    result: "pass",
    position: "yea",
    broke: false,
    partyMajority: null,
    billIdentifier: "HB 652",
    billTitle: "Regards township law",
    billPath: "/bills/oh/2025-2026/hb-652",
    chamberName: "House",
    committeeName: null,
    aye: 93,
    nay: 0,
    ...over,
  };
}

const render = (rows: RecordRow[]) => {
  const data: Data = {
    sessions: [session],
    session,
    stats: { total: 7, voted: 7, aye: 6, nay: 1, missed: 0, broke: 1 },
    counts: { all: rows.length, voted: rows.length, aye: rows.length, nay: 0, nv: 0, broke: 1 },
    rows,
    more: false,
    older: null,
    sources: [],
  };
  return renderToStaticMarkup(
    <VoteRecord
      data={data}
      query={{ session: null, filter: "all", q: "", before: null, start: 1 }}
      path="/people/x"
      href={() => "/people/x"}
    />,
  );
};

/** Each `selector { body }` rule in the site's CSS, with the @media query it sits in, if any. */
function rules(css: string): { media: string | null; selector: string; body: string }[] {
  const out: { media: string | null; selector: string; body: string }[] = [];
  const text = css.replace(/\/\*[\s\S]*?\*\//g, "");
  let media: string | null = null;
  let depth = 0;
  let start = 0;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (c === "{") {
      const head = text.slice(start, i).trim();
      if (head.startsWith("@")) {
        media = depth === 0 ? head : media;
        depth++;
        start = i + 1;
      } else {
        const end = text.indexOf("}", i);
        out.push({ media: depth > 0 ? media : null, selector: head, body: text.slice(i + 1, end) });
        i = end;
        start = i + 1;
      }
    } else if (c === "}") {
      depth = Math.max(0, depth - 1);
      if (depth === 0) media = null;
      start = i + 1;
    }
  }
  return out;
}

describe("the voting record's rows line up", () => {
  const all = rules(siteCss());
  const stacked = "@media (max-width: 640px)";

  it("renders a broke row and a normal row with the same first cell", () => {
    const html = render([row({ voteId: "a" }), row({ voteId: "b", broke: true, partyMajority: "nay", position: "yea" })]);
    expect(html).toContain('<table class="t stack vote-rows">');
    const rowsHtml = [...html.matchAll(/<tr( class="broke")?><td([^>]*)>Dec 2, 2026<\/td>/g)];
    expect(rowsHtml).toHaveLength(2);
    expect(rowsHtml.map((m) => Boolean(m[1]))).toEqual([false, true]);
    expect(rowsHtml[0]![2]).toBe(rowsHtml[1]![2]);
    expect(html).toContain("Broke with party; the party voted Nay");
  });

  it("gives no broke row a padding of its own, outside the vote page", () => {
    const padded = all.filter((r) => /tr\.broke/.test(r.selector) && !/\.vote-page/.test(r.selector) && /padding/.test(r.body));
    expect(padded).toEqual([]);
  });

  it("keeps a 12 px gutter for every row, desktop and stacked", () => {
    const desktop = all.find((r) => r.media === null && r.selector === ".pp-flat .t.vote-rows :is(th, td):first-child");
    expect(desktop?.body).toMatch(/padding-left:\s*12px/);
    const phoneRow = all.find((r) => r.media === stacked && r.selector === ".pp-flat .t.stack.vote-rows tr");
    expect(phoneRow?.body).toMatch(/padding-left:\s*12px/);
    const phoneCell = all.find((r) => r.media === stacked && r.selector === ".pp-flat .t.stack.vote-rows td:first-child");
    expect(phoneCell?.body).toMatch(/padding-left:\s*0/);
  });

  it("keeps the 3 px amber mark, desktop and stacked", () => {
    expect(all.some((r) => r.media === null && r.selector === "tr.broke td:first-child" && /inset 3px 0 0 var\(--warn\)/.test(r.body))).toBe(true);
    expect(all.some((r) => r.media === stacked && r.selector === ".t.stack tr.broke" && /inset 3px 0 0 var\(--warn\)/.test(r.body))).toBe(true);
  });
});

describe("the roll call link", () => {
  it("drops a motion that only says Passed and links the result instead", () => {
    const html = render([row({ voteId: "v1" })]);
    expect(html).not.toContain('<a href="/votes/v1">Passed</a>');
    expect(html.match(/href="\/votes\/v1"/g)).toHaveLength(1);
    expect(html).toContain('<a href="/votes/v1"><span class="result-ok">Passed</span>, 93 to 0</a>');
  });

  it("keeps a motion that says more than the result, and leaves the result plain", () => {
    const html = render([
      row({ voteId: "v3", billIdentifier: "HB 3", motion: "Refused to concur in Senate amendments", aye: 0, nay: 93 }),
    ]);
    expect(html).toContain('<a href="/votes/v3">Refused to concur in Senate amendments</a>');
    expect(html.match(/href="\/votes\/v3"/g)).toHaveLength(1);
  });

  it("keeps a committee name after a dropped motion", () => {
    const html = render([row({ voteId: "v4", committeeName: "Finance" })]);
    expect(html).toContain('<span class="note">Finance</span>');
    expect(html.match(/href="\/votes\/v4"/g)).toHaveLength(1);
  });

  it("keeps the motion when no bill line names the row", () => {
    const html = render([row({ voteId: "v5", billPath: null, billIdentifier: null, billTitle: null })]);
    expect(html).toContain('<a href="/votes/v5">Passed</a>');
  });

  it("calls a motion a repeat only when it is the row's own outcome word", () => {
    expect(motionRepeatsResult("Passed", "pass")).toBe(true);
    expect(motionRepeatsResult(" passed. ", "pass")).toBe(true);
    expect(motionRepeatsResult("Not adopted", "fail")).toBe(true);
    expect(motionRepeatsResult("Passed", "fail")).toBe(false);
    expect(motionRepeatsResult("Passed", null)).toBe(false);
    expect(motionRepeatsResult("Passed as amended", "pass")).toBe(false);
    expect(motionRepeatsResult("Do pass", "pass")).toBe(false);
  });
});

describe("the bill number", () => {
  it("underlines each word, not the space between them", () => {
    const html = render([row({})]);
    expect(html).toContain(
      '<div class="vr-bill"><a class="bill-no" href="/bills/oh/2025-2026/hb-652"><span>HB</span> <span>652</span></a> <span class="note">Regards township law</span></div>',
    );
    const css = siteCss();
    expect(css).toContain(".vote-rows a.bill-no { text-decoration: none; }");
    expect(css).toContain(".vote-rows a.bill-no > span { text-decoration: underline 1px var(--line-strong); }");
  });
});
