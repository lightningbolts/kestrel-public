// One recorded vote on the bill page: result, tally, threshold, bar, party table, roll call
// (design spec section 5, shortened for the bill page). Aye and Nay only.
import Link from "next/link";
import type { ReactNode } from "react";
import type { Cast, CastCount, Vote } from "@/lib/data/bills";
import { formatDate } from "@/lib/format";
import { castsIn, isReport, marginSentence, needed, partyTable, tally } from "@/lib/votes";
import { MemberName, positionWord, VoteBar, VoteMark } from "./Votes";
import { SourceLine } from "./SourceLine";

/** "House floor, Saturday, January 30", or the committee's name and the day. */
export function where(v: Vote): string {
  const place = v.committeeName ? `${v.committeeName}` : `${v.chamberName} floor`;
  return `${place}, ${formatDate(v.votedOn, { weekday: true })}`;
}

/** The named reasons inside "Not voting": " (Excused 2)", or " (Excused 1, Absent 1)". */
function otherBreakdown(casts: Cast[] | CastCount[]): string {
  const parts: string[] = [];
  for (const [position, word] of [
    ["excused", "Excused"],
    ["absent", "Absent"],
    ["present", "Present"],
  ] as const) {
    const n = castsIn(casts, position);
    if (n > 0) parts.push(`${word} ${n}`);
  }
  return parts.length > 0 ? ` (${parts.join(", ")})` : "";
}

export function resultWord(v: Vote): { word: string; cls: string } | null {
  if (!v.result) return null;
  const amendment = v.motionKind === "amendment";
  if (v.result === "pass") return { word: amendment ? "Adopted" : "Passed", cls: "result-ok" };
  return { word: amendment ? "Not adopted" : "Failed", cls: "result-bad" };
}

/**
 * `casts` are the named casts (the vote page), or with `rollHref` their counts by position and
 * party (the bill pages, K-411, decision 0469): the panel then links to the member list at
 * `rollHref` instead of drawing it, so a bill with fifty roll calls sends no member names.
 * `chamberHref` adds one link, "Open the full vote", to the vote page on a roll call (the bill page).
 * `bare` drops the header and the roll call, for the vote page, which shows both itself.
 */
export function VotePanel({
  vote,
  casts,
  href,
  chamberHref,
  rollHref,
  chamberChart,
  bare = false,
  timeZone,
}: {
  vote: Vote;
  casts: Cast[] | CastCount[];
  /** The vote page's member list; the panel links there and draws no names. */
  rollHref?: string;
  /** Inline chamber seat chart for the bill's most recent roll call vote. */
  chamberChart?: ReactNode;
  /** The legislature's zone, for the source line (decision 0114). */
  timeZone?: string;
  href?: string;
  chamberHref?: string;
  bare?: boolean;
}) {
  const result = resultWord(vote);
  const header = (
    <header className="mb-3">
      <p className="meta">
        {result ? <span className={result.cls}>{result.word}</span> : null}
        {result ? `, ${where(vote)}` : where(vote)}
      </p>
      <h3>{href ? <Link href={href}>{vote.motion}</Link> : vote.motion}</h3>
    </header>
  );
  if (vote.recordKind === "voice" || vote.recordKind === "unrecorded") {
    return (
      // Only text: no box (design spec section 4, "Containers").
      <article className="mb-4">
        {header}
        <p>This was a {vote.recordKind === "voice" ? "voice vote" : "vote without a roll call"}. The chamber recorded no names.</p>
        <SourceLine sources={[vote]} timeZone={timeZone} />
      </article>
    );
  }
  // Only named casts are listed here; counts link to the vote page instead.
  const named = rollHref ? null : (casts as Cast[]);
  const castCount = castsIn(casts);
  if (isReport(vote, casts)) {
    const counts = new Map<string, number>();
    for (const c of casts) counts.set(c.position, (counts.get(c.position) ?? 0) + ("n" in c ? c.n : 1));
    return (
      // The source line sits 8 px under the box, not inside it (design spec section 3; K-321).
      <article className="mb-4">
        <div className="box pad">
          {header}
          <p>
            Committee report signatures:{" "}
            {[...counts].map(([p, n]) => `${n} ${positionWord(p).toLowerCase()}`).join(", ") || "none recorded"}.
            Signatures on a committee report are not ayes or nays.
          </p>
          {castCount === 0 ? null : named ? (
            <RollCall casts={named} report />
          ) : (
            <RollLink href={rollHref!} count={castCount} report />
          )}
        </div>
        <SourceLine sources={[vote]} timeZone={timeZone} />
      </article>
    );
  }
  const t = tally(vote, casts);
  const need = needed(vote, t);
  const margin = need ? t.aye - need.needed : null;
  const parties = partyTable(casts);
  return (
    <article className="mb-4">
      <div className="box pad">
        {bare ? null : header}
        {vote.countsMatch === false ? (
          <p className="error">
            The member-by-member record does not add up to the counts the chamber reported. Alerts for this vote are
            held until someone checks it.
          </p>
        ) : null}
        <div className="aside-layout tight">
          <div>
            {/* One text node per line: a bill page draws fifty of these, so no `<!-- -->` splits (K-411). */}
            <div className="tally">{`${t.aye} to ${t.nay}`}</div>
            {need ? <p>{`${need.needed} ayes were needed, ${need.why}. ${marginSentence(margin)}`}</p> : null}
            <VoteBar aye={t.aye} nay={t.nay} total={vote.chamberSeats ?? t.total} needed={need?.needed} />
            <div className="key">
              <span>
                <i className="yea" />
                {`Aye ${t.aye}`}
              </span>
              <span>
                <i className="nay" />
                {`Nay ${t.nay}`}
              </span>
              <span>
                <i className="nv" />
                {`Not voting ${t.other}${otherBreakdown(casts)}`}
              </span>
              {need ? (
                <span>
                  <i className="tick" />
                  {`${need.needed} needed`}
                </span>
              ) : null}
            </div>
          </div>
          {parties.length > 0 ? (
            <div className="party-votes">
              {/* The vote page names the party table with a heading; the bill page's panel keeps it unnamed on screen (K-381). */}
              {bare ? (
                <h3 id={`parties-${vote.id}`} className="party-votes-h">
                  Votes by party
                </h3>
              ) : null}
              <table className="t" {...(bare ? { "aria-labelledby": `parties-${vote.id}` } : { "aria-label": "Votes by party" })}>
                <thead>
                  <tr>
                    <th>Party</th>
                    <th className="num">Aye</th>
                    <th className="num">Nay</th>
                    <th className="num">Not voting</th>
                  </tr>
                </thead>
                <tbody>
                  {parties.map((p) => (
                    <tr key={p.key}>
                      <td className={p.key}>{p.key === "none" ? "Party not on file" : p.name}</td>
                      <td className="num">{p.aye}</td>
                      <td className="num">{p.nay}</td>
                      <td className="num">{p.other}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}
        </div>
        {chamberChart ? <div className="vote-inline-chart">{chamberChart}</div> : null}
        {chamberHref && castCount > 0 ? (
          <div className="vote-links">
            <Link href={chamberHref}>Open the full vote</Link>
            {!bare && !named ? <RollLink href={rollHref!} count={castCount} /> : null}
          </div>
        ) : castCount > 0 && !bare && !named ? (
          <RollLink href={rollHref!} count={castCount} />
        ) : null}
        {castCount === 0 || bare || !named ? null : <RollCall casts={named} />}
      </div>
      <SourceLine sources={[vote]} timeZone={timeZone} />
    </article>
  );
}

/**
 * The way to the names behind a tally on the bill pages (K-411): a plain link to the vote page's
 * member list, which works with scripts off and keeps the names out of the bill page's response.
 */
function RollLink({ href, count, report = false }: { href: string; count: number; report?: boolean }) {
  return (
    <p className="roll-link">
      <Link href={href}>{report ? "Committee signatures" : "Full roll call"}</Link>{" "}
      <span className="note">{`(${count})`}</span>
    </p>
  );
}

/** The names behind a tally. A committee report lists signatures, never votes (rule 9). */
function RollCall({ casts, report = false }: { casts: Cast[]; report?: boolean }) {
  return (
    <details className="mt-4">
      <summary>
        {report ? "Committee signatures" : "Full roll call"} ({casts.length})
      </summary>
      <table className="t mt-2">
        <thead>
          <tr>
            <th>Member</th>
            <th>{report ? "Signature" : "Vote"}</th>
          </tr>
        </thead>
        <tbody>
          {casts.map((c, i) => (
            <tr key={`${c.personId ?? c.name}-${i}`}>
              <td>
                <MemberName personId={c.personId} name={c.name} party={c.party} district={c.district} />
              </td>
              <td>
                <VoteMark position={c.position} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </details>
  );
}
