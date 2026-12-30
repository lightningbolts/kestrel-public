// The toast words of an undone bulk change (K-940, decision 0841). Pure.
import { formatCount } from "@/lib/format";
import type { BulkKind } from "@/lib/data/undoBulk";

const bills = (n: number) => (n === 1 ? "1 bill" : `${formatCount(n)} bills`);
const THING: Record<BulkKind, string> = { assign: "the owner change", position: "the position change", copy: "adding to the list" };

/** "Undid the owner change on 3 bills. 1 bill was left as it is because someone changed it since." */
export function bulkUndoneLine(kind: BulkKind, undone: number, skipped: number): string {
  const left =
    skipped === 0
      ? ""
      : ` ${bills(skipped)} ${skipped === 1 ? "was" : "were"} left as ${skipped === 1 ? "it is" : "they are"} because ${skipped === 1 ? "it was" : "they were"} changed since.`;
  if (undone === 0) return skipped > 0 ? `Nothing was undone.${left}` : "Nothing was undone.";
  return `Undid ${THING[kind]} on ${bills(undone)}.${left}`;
}
