// The voting record keeps the whole session's figures in view while a bill search narrows the
// filter counts (decision 0052), and shows them only once when there is no search.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { VoteRecord } from "@/components/VoteRecord";
import type { VoteRecord as Data, VoteRecordQuery } from "@/lib/data/voteRecord";

const session = { id: "0190f0aa-0000-7000-8000-000000000001", name: "2027-28 session", rollCalls: 418 };
const data: Data = {
  sessions: [session],
  session,
  stats: { total: 418, voted: 412, aye: 300, nay: 112, missed: 6, broke: 18 },
  counts: { all: 2, voted: 2, aye: 2, nay: 0, nv: 0, broke: 0 },
  rows: [],
  more: false,
  older: null,
  sources: [],
};
const query = (q: string): VoteRecordQuery => ({ session: null, filter: "all", q, before: null, start: 1 });
const render = (q: string) =>
  renderToStaticMarkup(
    <VoteRecord
      data={data}
      query={query(q)}
      path="/wa/people/x"
      href={(c) => `/wa/people/x?${new URLSearchParams(Object.entries(c).filter((e): e is [string, string] => e[1] !== null))}`}
    />,
  );

describe("voting record figures", () => {
  it("shows the session figures beside the search counts during a search", () => {
    const html = render("HB 1427");
    expect(html).toContain('class="record-stats"');
    expect(html).toMatch(/missed <\/span><a [^>]*href="\/wa\/people\/x\?vote=nv"[^>]*>6<\/a>/);
    expect(html).toContain("Not voting 0");
  });

  it("leaves the figures to the filter counts when there is no search", () => {
    expect(render("")).not.toContain("record-stats");
  });
});
