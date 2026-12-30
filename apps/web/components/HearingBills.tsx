// The bills on one hearing's agenda, each linked to its bill page (K-450): a muted line of bill
// numbers under a hearing in a short list, such as a committee page's.
import Link from "next/link";
import type { HearingRow } from "@/lib/data/public";

export function HearingBills({ items }: { items: HearingRow["items"] }) {
  // The same bill can sit on one agenda twice (a hearing, then a vote); it is listed once.
  const seen = new Set<string>();
  const bills = items.filter((i) => {
    if (!i.identifier || !i.path || seen.has(i.path)) return false;
    seen.add(i.path);
    return true;
  });
  return (
    <div className="note">
      {bills.map((i, n) => (
        <span key={i.path}>
          {n > 0 ? ", " : ""}
          <Link className="bill-no" href={i.path!} prefetch={false}>
            {i.identifier}
          </Link>
        </span>
      ))}
    </div>
  );
}
