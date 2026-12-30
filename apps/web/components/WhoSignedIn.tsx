// "Who signed in" on the bill page (design spec section 11, decision 0524): for each hearing that
// heard the bill, newest first, a table of organizations by position (Support, Oppose, Other) and
// how they took part, then one line of counts for individuals. Never a person's name (AGENTS.md rule
// 11): the props carry organization names from core.orgs and numbers, nothing else. Copy by Neon,
// used word for word.
import Link from "next/link";
import { SourceLine } from "@/components/SourceLine";
import { formatCount, formatDate } from "@/lib/format";
import type { HearingSignIns, IndividualCount, TestimonyMode, TestimonyPosition } from "@/lib/data/testimony";

/** The design spec's position labels (section 11), with navy for support and amber for oppose. */
export const POSITION_LABEL: Record<TestimonyPosition, string> = { pro: "Support", con: "Oppose", other: "Other" };
const POSITION_CLASS: Record<TestimonyPosition, string | undefined> = { pro: "pos-support", con: "pos-oppose", other: undefined };

export const MODE_LABEL: Record<TestimonyMode, string> = {
  testify: "Spoke",
  position_only: "Signed in only",
  written: "Written testimony",
};

/** "{committee} — {date}", or "{chamber} hearing — {date}" when the hearing names no committee. */
export function hearingLine(h: Pick<HearingSignIns, "committeeName" | "chamberName" | "day">): string {
  const date = formatDate(h.day);
  if (h.committeeName) return `${h.committeeName} — ${date}`;
  if (h.chamberName) return `${h.chamberName} hearing — ${date}`;
  return date;
}

const FRAGMENTS: Record<TestimonyPosition, [one: string, many: string]> = {
  pro: ["1 person supported it", "people supported it"],
  con: ["1 person opposed it", "people opposed it"],
  other: ["1 person took no position", "people took no position"],
};

/**
 * One line of counts for individuals, per position in the order support, oppose, other, leaving out
 * a position with none: "41 people supported it, 12 opposed it" style, no closing period (spec
 * example). Null when no individual signed in.
 */
export function individualsLine(counts: readonly IndividualCount[]): string | null {
  const parts: string[] = [];
  for (const p of ["pro", "con", "other"] as const) {
    const n = counts.filter((c) => c.position === p).reduce((s, c) => s + c.count, 0);
    if (n <= 0) continue;
    const [one, many] = FRAGMENTS[p];
    parts.push(n === 1 ? one : `${formatCount(n)} ${many}`);
  }
  return parts.length > 0 ? parts.join(", ") : null;
}

function HearingBlock({ h }: { h: HearingSignIns }) {
  const individuals = individualsLine(h.individuals);
  return (
    <div className="box pad box-stack">
      <h3 className="m-0">{hearingLine(h)}</h3>
      {h.orgs.length === 0 ? (
        <p className="m-0">No organizations signed in.</p>
      ) : (
        <div className="scroll-x">
          <table className="t">
            <thead>
              <tr>
                <th scope="col">Organization</th>
                <th scope="col">Position</th>
                <th scope="col">Participation</th>
                <th scope="col" className="num">
                  People
                </th>
              </tr>
            </thead>
            <tbody>
              {h.orgs.map((o, i) => (
                <tr key={`${o.org}-${o.position}-${o.mode}-${i}`}>
                  <td>
                    {h.orgIds?.[o.org] ? (
                      <Link href={`/lobbying/orgs/${h.orgIds[o.org]}`} prefetch={false}>
                        {o.org}
                      </Link>
                    ) : (
                      o.org
                    )}
                  </td>
                  <td>
                    <span className={POSITION_CLASS[o.position]}>{POSITION_LABEL[o.position]}</span>
                  </td>
                  <td>{MODE_LABEL[o.mode]}</td>
                  <td className="num">{formatCount(o.people)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {individuals ? (
        <p className="m-0">{individuals}</p>
      ) : h.orgs.length > 0 ? (
        <p className="m-0">No individuals signed in on their own.</p>
      ) : null}
    </div>
  );
}

/**
 * The panel: its heading and source line, then a box per hearing, or the legislature's empty line.
 * `read` is the newest finished run of the legislature's witness list adapter, or null.
 */
export function WhoSignedIn({
  hearings,
  timeZone,
  empty,
  read,
  className = "section",
}: {
  hearings: readonly HearingSignIns[];
  timeZone: string;
  empty: string;
  read: { adapter: string; asOf: Date | string } | null;
  className?: string;
}) {
  return (
    <section className={className} id="who-signed-in" aria-labelledby="who-signed-in-h">
      <div className="section-head">
        <h2 id="who-signed-in-h">Who signed in</h2>
        <SourceLine sources={[]} fallback={read} timeZone={timeZone} />
      </div>
      {hearings.length === 0 ? (
        <p className="empty box">{empty}</p>
      ) : (
        <div className="stack">
          {hearings.map((h) => (
            <HearingBlock key={h.itemId} h={h} />
          ))}
          <p className="note m-0">Kestrel shows organizations by name and counts individuals without naming them.</p>
        </div>
      )}
    </section>
  );
}
