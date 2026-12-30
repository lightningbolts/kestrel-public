// What legislatures are proposing on one question of a topic, beside what each state's law says today
// (K-1205, decision 0976). Bills are matched by the words of their titles and summaries, and nothing
// here says what a bill would do. The trend counts only legislatures held for both periods.
import Link from "next/link";
import type { ReactNode } from "react";
import { PhoneRows } from "@/components/PhoneRows";
import { Cell } from "@/components/topics/TopicPolicies";
import { trendOf, type Trend } from "@/lib/data/topicCompare";
import { formatCount, plural } from "@/lib/format";
import { later } from "@/lib/phoneRows";
import { TOPIC_PLACES } from "@/lib/topicAlertKinds";
import { billsListHref } from "@/lib/topics/address";
import type { Policy } from "@/lib/topics/policies";
import { topicToday, type Proposals, type ReadResult } from "@/lib/topics/reads";

const ROWS = 12;

/** The change between two periods in words, "so far" while the later one still runs. */
function change({ earlier, later: last, was, now }: Trend): string {
  const soFar = Number(last.slice(-4)) >= Number(topicToday().slice(0, 4)) ? " so far" : "";
  const from = `${formatCount(was.bills)} in ${earlier} to ${formatCount(now.bills)} in ${last}${soFar}.`;
  return now.bills === was.bills ? `Bills held steady, at ${formatCount(now.bills)} in ${earlier} and in ${last}${soFar}.` : `Bills ${now.bills > was.bills ? "rose" : "fell"} from ${from}`;
}

export async function PolicyProposals({ policy, q, promise, billBase, billsListBase, sources }: {
  policy: Policy;
  q: string;
  promise: Promise<ReadResult<Proposals>>;
  billBase?: string;
  billsListBase?: string;
  sources?: ReactNode;
}) {
  const res = await promise;
  const title = <h3 className="topic-part">What legislatures are proposing <span className="topic-tag">Bills, not current law</span></h3>;
  if (res.kind === "timeout") return <>{title}<p className="note" role="status">The bills on this question took too long to count. Reload the page to try again.</p></>;
  const { cube, held, newest } = res.value;
  const sum = (group?: string, abbr?: string) => cube.cells.reduce((n, c) => (group && c.group !== group) || (abbr && c.abbr !== abbr) ? n : n + c.bills, 0);
  const total = sum();
  const on = policy.bills ? "this question" : "the whole topic";
  if (total === 0) return <>{title}<p className="note">{`No bill Kestrel holds matches ${on} by its title or summary. A bill worded another way may exist.`}</p></>;
  const trend = trendOf(cube, held);
  const rows = [...new Set(cube.cells.map((c) => c.abbr))]
    .map((abbr) => ({ abbr, name: TOPIC_PLACES[abbr] ?? abbr.toUpperCase(), bills: sum(undefined, abbr), enacted: sum("enacted", abbr), open: sum("open", abbr), newest: newest.find((b) => b.abbr === abbr) }))
    .sort((a, b) => b.bills - a.bills || a.name.localeCompare(b.name));
  const table = (from: number, to: number) => (
    <div className="box scroll-x topic-table-wrap">
      <table className="t k-tbl stack" data-topic-proposals="">
        <thead><tr><th scope="col">Legislature</th><th scope="col">Law today</th><th scope="col" className="num">Bills</th><th scope="col" className="num">Became law</th><th scope="col" className="num">Open</th><th scope="col">Recent bill</th></tr></thead>
        <tbody>
          {rows.slice(from, to).map((r, i) => (
            <tr key={r.abbr} data-abbr={r.abbr} {...later(i)}>
              <td data-label=""><strong>{r.name}</strong></td>
              <td data-label="Law today">{r.abbr === "us" || r.abbr === "pr" ? <span className="muted">Not compared</span> : <Cell policy={policy} abbr={r.abbr} />}</td>
              <td data-label="Bills" className="num">{formatCount(r.bills)}</td>
              <td data-label="Became law" className="num">{formatCount(r.enacted)}</td>
              <td data-label="Open" className="num">{formatCount(r.open)}</td>
              <td data-label="Recent bill">{r.newest ? <><Link href={billBase ? `${billBase}/${r.newest.id}` : r.newest.path} prefetch={false}>{r.newest.identifier}</Link><span className="topic-bill-title">{r.newest.title}</span></> : null}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
  return (
    <>
      {title}
      <p className="topic-verdict"><strong>{plural(total, "bill")}</strong>{` in ${plural(rows.length, "legislature")} match ${on}: ${formatCount(sum("enacted"))} became law, ${formatCount(sum("open"))} are open and ${formatCount(sum("ended"))} ended without becoming law. `}<Link href={billsListHref(q, billsListBase)} prefetch={false}>See the bills</Link></p>
      {trend ? <p>{`${change(trend)} Only the ${trend.both} legislatures whose bills Kestrel holds for both periods are counted: ${formatCount(trend.was.places)} of them had such a bill, then ${formatCount(trend.now.places)}.`}</p> : null}
      <p className="note">Matched by words in titles and summaries, not read by an AI model. Some may be on something else, and a bill worded another way is missed. A bill is not law until it is enacted.</p>
      <PhoneRows total={Math.min(ROWS, rows.length)} noun="legislatures">{table(0, ROWS)}</PhoneRows>
      {rows.length > ROWS ? <details className="more topic-rest"><summary>{`Show ${rows.length - ROWS} more`}</summary>{table(ROWS, rows.length)}</details> : null}
      {sources}
    </>
  );
}
