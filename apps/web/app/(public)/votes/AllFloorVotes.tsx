// Every legislature's floor roll calls, newest first (K-1044, decision 0912): the floor votes page
// with "All legislatures" chosen. It pages by keyset ("Next page" after the last roll call shown),
// with no count, so the list of every roll call costs what one legislature's first page does. The
// Chamber column names the legislature over each chamber; the chamber, vote type, and quick lists
// belong to one legislature, so they wait until one is chosen.
import type { CSSProperties } from "react";
import Link from "next/link";
import type { ClientBase } from "pg";
import { sharedRead } from "@/lib/cache";
import { FloorVoteFilterPanel } from "@/components/FloorVoteFilters";
import { FloorVoteTally } from "@/components/FloorVoteTally";
import { PageShell } from "@/components/PageShell";
import { Pager } from "@/components/Pager";
import { SourceLine } from "@/components/SourceLine";
import { one } from "@/lib/page";
import { rangeSummary, withQuery } from "@/lib/paging";
import { jurisdictionsWithBills, withPublic } from "@/lib/data/public";
import { ALL_FLOOR_VOTES, allFloorVotePage, outOfTime } from "@/lib/data/floorVotes";
import { legislatureLabel } from "@/lib/data/bill-filters";
import { formatDate, sharedZone } from "@/lib/format";
import { chamberShortName } from "@/lib/chambers";
import { isNomination, nominationNumber, resultWords } from "@/lib/floorVoteWords";
import { floorVoteQuery, floorVotesHref, hasFloorVoteFilters, NO_FLOOR_VOTE_FILTERS, parseFloorVoteFilters, type FloorVoteFilters } from "@/lib/vote-filters";

type Search = Record<string, string | string[] | undefined>;

/** The first row's number on this page, from the address: a whole number from 1, else 1. */
function startOf(raw: string | undefined): number {
  return raw && /^\d{1,7}$/.test(raw) && Number(raw) >= 1 ? Number(raw) : 1;
}

export async function AllFloorVotes({ sp }: { sp: Search }) {
  const parsed = parseFloorVoteFilters(sp);
  // Chamber and vote type name one legislature's chambers and records, so they are dropped here.
  const filters: FloorVoteFilters = { ...parsed.filters, chamber: null, kind: "all" };
  const after = one(sp.after) ?? null;
  const start = after ? startOf(one(sp.n)) : 1;
  const read = async (client: ClientBase) => {
    const page = await allFloorVotePage(client, { after, result: filters.result, from: filters.from, to: filters.to, q: filters.q || null });
    const states = await jurisdictionsWithBills(client);
    return { ...page, states };
  };
  const narrowed = Boolean(filters.result || filters.from || filters.to);
  // The same for every reader, so it comes from the shared cache keyed by checked values (decision
  // 0037); search words go straight to the database, as on the one legislature's list.
  // A search that runs out of time says so, with the filters still there to narrow it (K-1047).
  let late = false;
  const data = filters.q
    ? await withPublic(read).catch(async (error: unknown) => {
        if (!outOfTime(error)) throw error;
        late = true;
        return { rows: [], more: false, next: null, missing: false, limit: 0, states: await withPublic(jurisdictionsWithBills) };
      })
    : await sharedRead(["floor-votes", ALL_FLOOR_VOTES, after ?? "", ...(narrowed ? ["n", filters.result, filters.from, filters.to] : [])], read);
  const label = new Map(data.states.map((s) => [s.abbr, legislatureLabel(s)]));
  const zone = new Map(data.states.map((s) => [s.abbr, s.timezone]));
  const query = floorVoteQuery(ALL_FLOOR_VOTES, filters);
  // The column is as wide as the longest word it holds, legislature or chamber (as on one legislature's list).
  const chamberCh = Math.max(
    6,
    ...data.rows.flatMap((v) => [chamberShortName(v.chamberName), label.get(v.legislature ?? "") ?? ""].map((t) => t.length)),
  );
  const searched = Boolean(filters.result || filters.q || filters.from || filters.to);
  const clearHref = hasFloorVoteFilters(filters) ? floorVotesHref(ALL_FLOOR_VOTES, NO_FLOOR_VOTE_FILTERS, {}) : null;
  const first = withQuery("/votes", query, {});
  return (
    <PageShell crumbs="Kestrel / Floor votes" title="Floor votes" meta="Every floor roll call, newest first. Each row opens the full roll call.">
      <FloorVoteFilterPanel
        state={ALL_FLOOR_VOTES}
        filters={filters}
        typed={parsed.typed}
        errors={parsed.errors}
        legislatures={[{ value: ALL_FLOOR_VOTES, label: "All legislatures" }, ...data.states.map((s) => ({ value: s.abbr, label: legislatureLabel(s) }))]}
        currentState={ALL_FLOOR_VOTES}
        chambers={[]}
        appointmentsLabel={null}
        // The page's place in the list is the line over it; there is no count to give (keyset paging).
        sentence={rangeSummary({ one: "Roll call", many: "Roll calls" }, start, data.rows.length) ?? ""}
        clearHref={clearHref}
      >
        <div className="floor-votes-page">
          {data.rows.length === 0 ? (
            <p className="empty box">{late ? "This search took too long. Choose one legislature or a shorter range of dates." : searched ? "No floor roll calls match these filters." : "No floor roll calls are on file."}</p>
          ) : (
            <div className="scroll-x">
              <table role="table" className="t floor-votes" key={after ?? "first"} style={{ "--chamber-ch": chamberCh } as CSSProperties}>
                <thead role="rowgroup">
                  <tr role="row">
                    <th role="columnheader" className="col-date">Date</th>
                    <th role="columnheader" className="col-chamber">Chamber</th>
                    <th role="columnheader" className="col-bill">Bill</th>
                    <th role="columnheader" className="col-motion">Motion</th>
                    <th role="columnheader" className="col-result">Result</th>
                    <th role="columnheader" className="col-bar">Aye and Nay</th>
                  </tr>
                </thead>
                <tbody role="rowgroup">
                  {data.rows.map((v) => {
                    const result = resultWords(v);
                    return (
                      <tr role="row" key={v.id}>
                        <td role="cell" className="col-date nowrap">{formatDate(v.votedOn)}</td>
                        <td role="cell" className="col-chamber">
                          <div className="note">{label.get(v.legislature ?? "") ?? ""}</div>
                          {chamberShortName(v.chamberName)}
                        </td>
                        <td role="cell" className="col-bill">
                          {v.billPath ? (
                            <Link className="bill-no" href={v.billPath} prefetch={false}>
                              {v.billIdentifier}
                            </Link>
                          ) : isNomination(v) ? (
                            <span className="note">{nominationNumber(v.motion) ? `Nomination ${nominationNumber(v.motion)}` : "Nomination"}</span>
                          ) : (
                            <span className="note">No bill</span>
                          )}
                        </td>
                        <td role="cell" className="log-main">
                          <Link href={`/votes/${v.id}`} prefetch={false}>{v.motion}</Link>
                        </td>
                        <td role="cell" className="col-result nowrap">
                          {result ? <span className={result.ok ? "result-ok" : "result-bad"}>{result.text}</span> : null}
                        </td>
                        <td role="cell" className="log-end col-bar">
                          <FloorVoteTally v={v} />
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
          <Pager
            firstHref={after ? first : null}
            nextHref={data.next ? withQuery("/votes", query, { after: data.next, n: String(start + data.rows.length) }) : null}
          />
          <SourceLine sources={data.rows} timeZone={sharedZone(data.rows.map((v) => ({ legislature: v.legislature, timeZone: zone.get(v.legislature ?? "") })))} />
        </div>
      </FloorVoteFilterPanel>
    </PageShell>
  );
}
