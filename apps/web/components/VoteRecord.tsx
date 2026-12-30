// A person's voting record (decision 0039): the filters with their counts, which say the
// session's figures once (decision 0052), a search by bill number or title words, and one page of
// roll calls. While a search narrows the counts, one sentence keeps the whole session's figures. Filters and the search keep the scroll position; the pager goes to the list's heading.
import Form from "next/form";
import Link from "next/link";
import { Fragment } from "react";
import { MenuSelect } from "./MenuSelect";
import { Pager } from "./Pager";
import { Segmented } from "./Segmented";
import { SourceLine } from "./SourceLine";
import { positionWord, VoteMark } from "./Votes";
import { formatCount, formatDate, plural } from "@/lib/format";
import { rangeSummary } from "@/lib/paging";
import { statsParts, VOTE_FILTERS, type VoteRecord as Record_, type VoteRecordQuery } from "@/lib/data/voteRecord";

const EMPTY: Record<VoteRecordQuery["filter"], string> = {
  all: "No roll calls in this session.",
  voted: "No Aye or Nay votes in this session.",
  aye: "No Aye votes in this session.",
  nay: "No Nay votes in this session.",
  nv: "No missed roll calls in this session.",
  broke: "No party breaks in this session.",
};

// A motion that is only an outcome word ("Passed", Ohio's motion text) says nothing the Result column
// does not; the row then links the roll call from its result (decision 0486).
const OUTCOME: Record<"pass" | "fail", ReadonlySet<string>> = {
  pass: new Set(["pass", "passed", "adopted", "carried", "agreed", "agreed to", "prevailed"]),
  fail: new Set(["fail", "failed", "not adopted", "lost", "rejected", "defeated"]),
};

/** True when the motion only repeats the row's result. */
export function motionRepeatsResult(motion: string, outcome: "pass" | "fail" | null): boolean {
  if (!outcome) return false;
  const words = motion.toLowerCase().replace(/[^a-z ]+/g, " ").replace(/\s+/g, " ").trim();
  return OUTCOME[outcome].has(words);
}

/** "HB 652" with each word its own span, so the link's underline skips the space between them. */
function billNumber(identifier: string | null) {
  const words = (identifier ?? "").split(/\s+/).filter(Boolean);
  return words.map((w, i) => (
    <Fragment key={i}>
      {i > 0 ? " " : null}
      <span>{w}</span>
    </Fragment>
  ));
}

function result(r: Record_["rows"][number]): { word: string; cls: string } | null {
  if (!r.result) return null;
  const amendment = r.motionKind === "amendment";
  if (r.result === "pass") return { word: amendment ? "Adopted" : "Passed", cls: "result-ok" };
  return { word: amendment ? "Not adopted" : "Failed", cls: "result-bad" };
}

export function VoteRecord({
  data,
  query,
  path,
  href,
  keep = {},
  timeZone,
  fallback = null,
  className = "section pp-sub",
}: {
  data: Record_;
  /** The member's legislature's zone, for the source line (decision 0114). */
  timeZone?: string;
  query: VoteRecordQuery;
  /** The person page's path, the search form's action. */
  path: string;
  /** A link to the person page with some voting record values changed; null removes one. */
  href: (changes: Record<string, string | null>) => string;
  /**
   * The page's other query values, such as the sponsored-bills pager. A GET form sends only its
   * own fields, so the forms carry these as hidden inputs to keep the rest of the page in place.
   */
  keep?: Record<string, string | undefined>;
  /** The legislature's newest read, which an empty record cites instead of no source (Neon N-04). */
  fallback?: { adapter: string | null; asOf: Date | string | null } | null;
  /** The section's own classes: the person page's band keeps the main column's width. */
  className?: string;
}) {
  const { session, stats, counts, rows } = data;
  const kept = Object.entries(keep).map(([name, value]) =>
    value ? <input key={name} type="hidden" name={name} value={value} /> : null,
  );
  const heading = (
    <div className="section-head">
      <h2 id="votes-h">Voting record</h2>
      {data.sessions.length > 1 && session ? (
        <Form action={path} scroll={false} data-keep-scroll="" className="menu-form">
          {kept}
          {query.filter !== "all" ? <input type="hidden" name="vote" value={query.filter} /> : null}
          {query.q ? <input type="hidden" name="vq" value={query.q} /> : null}
          <MenuSelect
            name="vsession"
            label="Session"
            defaultValue={session.id}
            submitOnChange
            options={data.sessions.map((s) => ({ value: s.id, label: s.name, help: plural(s.rollCalls, "roll call", "roll calls") }))}
          />
          <noscript>
            <button className="btn" type="submit">
              Show
            </button>
          </noscript>
        </Form>
      ) : session ? (
        <span className="note">{session.name}</span>
      ) : null}
    </div>
  );
  if (!session) {
    return (
      <section className={className} id="votes" aria-labelledby="votes-h">
        {heading}
        <p className="empty">No roll calls are recorded for this legislator yet.</p>
        <SourceLine sources={[]} fallback={fallback} timeZone={timeZone} />
      </section>
    );
  }
  // Filters and the search start the list again from its newest roll call.
  const fresh = { votesBefore: null, votesN: null };
  const last = rows[rows.length - 1];
  const total = counts[query.filter];
  return (
    <section className={className} id="votes" aria-labelledby="votes-h">
      {heading}
      {query.q ? (
        <p className="record-stats">
          {statsParts(stats, session.name).map((p, i) =>
            p.filter ? (
              <Link key={i} href={href({ ...fresh, vote: p.filter, vq: null })} scroll={false} data-keep-scroll="">
                {p.text}
              </Link>
            ) : (
              <span key={i}>{p.text}</span>
            ),
          )}
        </p>
      ) : null}
      <div className="record-controls">
        <Segmented
          label="Filter the voting record"
          current={query.filter}
          scroll={false}
          options={VOTE_FILTERS.map((f) => ({
            value: f.value,
            label: `${f.label} ${formatCount(counts[f.value])}`,
            href: href({ ...fresh, vote: f.value === "all" ? null : f.value }),
          }))}
        />
        <Form action={path} scroll={false} data-keep-scroll="" className="menu-form" role="search">
          {kept}
          {query.session ? <input type="hidden" name="vsession" value={query.session} /> : null}
          {query.filter !== "all" ? <input type="hidden" name="vote" value={query.filter} /> : null}
          <label htmlFor="vq" className="label-inline mb-0">
            Bill number or title words
          </label>
          <input id="vq" name="vq" type="text" defaultValue={query.q} maxLength={80} size={18} />
          <button className="btn" type="submit">
            Search
          </button>
          {query.q ? (
            <Link href={href({ ...fresh, vq: null })} scroll={false} data-keep-scroll="">
              Clear the search
            </Link>
          ) : null}
        </Form>
      </div>
      {rows.length === 0 ? (
        <p className="empty">
          {query.before
            ? "No older roll calls. "
            : query.q
              ? `No roll calls on bills matching "${query.q}"${query.filter === "all" ? "" : " with this filter"}. `
              : `${EMPTY[query.filter]} `}
          {query.before ? (
            <Link href={href(fresh) + "#votes"} scroll={false} data-keep-scroll="">
              Back to the newest roll calls
            </Link>
          ) : null}
        </p>
      ) : (
        <div className="scroll-x pp-flat">
          <table className="t stack vote-rows">
            <thead>
              <tr>
                <th className="col-date">Date</th>
                <th>Roll call</th>
                <th className="col-vote">Vote</th>
                <th className="col-result">Result</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => {
                const res = result(r);
                const href = `/votes/${r.voteId}`;
                // The motion names the roll call unless it only repeats the result and a bill line
                // names the row; then the result links the roll call, so it is linked once.
                const showMotion = !(r.billPath && motionRepeatsResult(r.motion, r.result));
                const tally = (
                  <>
                    {res ? <span className={res.cls}>{res.word}</span> : null}
                    {res ? ", " : ""}
                    {r.aye} to {r.nay}
                  </>
                );
                return (
                  <tr key={r.voteId} className={r.broke ? "broke" : undefined}>
                    <td className="nowrap">{formatDate(r.votedOn)}</td>
                    <td data-label="Roll call">
                      {r.billPath ? (
                        <div className="vr-bill">
                          <Link className="bill-no" href={r.billPath}>
                            {billNumber(r.billIdentifier)}
                          </Link>{" "}
                          <span className="note">{r.billTitle}</span>
                        </div>
                      ) : null}
                      {showMotion ? <Link href={href}>{r.motion}</Link> : null}
                      {r.committeeName ? (
                        <span className="note">
                          {showMotion ? ", " : ""}
                          {r.committeeName}
                        </span>
                      ) : null}
                    </td>
                    <td data-label="Vote">
                      <VoteMark position={r.position} />
                      {r.broke ? (
                        <div className="note">
                          Broke with party{r.partyMajority ? `; the party voted ${positionWord(r.partyMajority)}` : ""}
                        </div>
                      ) : null}
                    </td>
                    <td data-label="Result" className="nowrap">
                      {showMotion ? tally : <Link href={href}>{tally}</Link>}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      <Pager
        summary={rangeSummary({ one: "Roll call", many: "Roll calls" }, query.start, rows.length, total)}
        firstHref={query.before ? href(fresh) : null}
        firstLabel="Newest roll calls"
        nextHref={
          data.more && last ? href({ votesBefore: last.voteId, votesN: String(query.start + rows.length) }) : null
        }
        nextLabel="Show older roll calls"
      />
      <SourceLine sources={rows.length > 0 ? data.sources : []} fallback={fallback} timeZone={timeZone} />
    </section>
  );
}
