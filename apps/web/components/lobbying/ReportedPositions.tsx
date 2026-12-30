// The positions a state's lobbying reports take on a bill (K-978, decision 0875), newest first: navy
// for support, amber for oppose (design spec), every other one in the plain ink, with the reports'
// own words folded under it. It shows what was reported and never guesses: a report that states no
// position has none here.
import { More } from "@/components/More";
import { monthLabel, positionWord, type ReportedPosition } from "@/lib/data/lobbyingLabels";

const TONE: Record<string, string> = { support: "pos-support", oppose: "pos-oppose" };

export function ReportedPositions({ positions }: { positions: ReportedPosition[] | undefined }) {
  if (!positions?.length) return <span className="note">None stated</span>;
  const words = [...new Set(positions.flatMap((p) => p.words))].filter(Boolean);
  return (
    <>
      {positions.map((p) => (
        <span key={p.position} className="block">
          <b className={TONE[p.position]}>{positionWord(p.position)}</b>
          {positions.length > 1 ? <span className="note">, last in {monthLabel(p.last)}</span> : null}
        </span>
      ))}
      {words.length ? (
        <More label="As written">
          <ul className="lobby-list">
            {words.map((w) => (
              <li key={w}>{w}</li>
            ))}
          </ul>
        </More>
      ) : null}
    </>
  );
}
