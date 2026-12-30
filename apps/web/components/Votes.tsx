// Vote marks and the vote bar (design spec section 5). Aye and Nay, never Yes and No.
import { seatHref } from "@/lib/seats";
import { PersonName } from "./PersonName";

const WORDS: Record<string, string> = {
  aye: "Aye",
  nay: "Nay",
  present: "Present",
  not_voting: "Not voting",
  excused: "Excused",
  absent: "Absent",
  paired_aye: "Paired aye",
  paired_nay: "Paired nay",
  do_pass: "Do pass",
  do_not_pass: "Do not pass",
  without_recommendation: "Without recommendation",
  refer: "Refer",
};

export const SIGNATURES = new Set(["do_pass", "do_not_pass", "without_recommendation", "refer"]);

export function positionWord(position: string): string {
  return WORDS[position] ?? position;
}

export function VoteMark({ position }: { position: string }) {
  const cls = SIGNATURES.has(position)
    ? "sq sig"
    : position === "aye" || position === "paired_aye"
      ? "sq aye"
      : position === "nay" || position === "paired_nay"
        ? "sq nay"
        : "sq out";
  return (
    <span className="mark">
      <span className={cls} aria-hidden="true" />
      {positionWord(position)}
    </span>
  );
}

export function VoteBar({
  aye,
  nay,
  total,
  needed,
  small,
}: {
  aye: number;
  nay: number;
  total: number;
  needed?: number | null;
  small?: boolean;
}) {
  const base = Math.max(total, aye + nay, 1);
  // Two decimals are finer than a pixel and keep a page of fifty bars short (K-411).
  const pct = (n: number) => `${Math.round((10000 * n) / base) / 100}%`;
  return (
    <div
      className={small ? "vbar small" : "vbar"}
      role="img"
      aria-label={`${aye} aye, ${nay} nay, ${Math.max(base - aye - nay, 0)} not voting${needed ? `, ${needed} needed` : ""}`}
    >
      <span className="a" style={{ width: pct(aye) }} />
      <span className="n" style={{ width: pct(nay) }} />
      {needed ? <span className="tick" style={{ left: `calc(${pct(needed)} - 1px)` }} /> : null}
    </div>
  );
}

/**
 * A member in a roll call: the name as a link to the profile when Kestrel knows the person, then
 * the party suffix, drawn by PersonName like every other name (design spec section 4; K-321).
 */
export function MemberName({
  personId,
  name,
  party,
  district,
}: {
  personId?: string | null;
  name: string;
  party: string | null;
  district: string | null;
}) {
  const id = personId && seatHref({ personId }) ? personId : null;
  return <PersonName id={id} name={name} party={party} district={district} />;
}
