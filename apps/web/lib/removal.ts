// The words of a removal that deletes positions (K-912, decision 0813), shared by the confirm's
// look ahead (lib/data/lists), the no-script count in the table (components/BillTable), and
// Track this bill. Pure, so a server component and the data layer read the same line.
import { formatCount } from "@/lib/format";

/** "This is its last list and will delete 3 positions."; null when the removal deletes none. */
export function removalLine(positions: number): string | null {
  if (positions <= 0) return null;
  return `This is its last list and will delete ${positions === 1 ? "1 position" : `${formatCount(positions)} positions`}.`;
}

/** The question's line when a removal deletes no position (K-1076): what is safe, and the way back. */
export const NOTHING_LOST = "No positions will be deleted. You can undo this right after.";

/** The line when the count could not be read (K-1076). The server counts again and refuses to delete. */
export const NOT_CHECKED = "Kestrel could not check for positions. If this would delete any, no bill is removed.";

/** The toast after a list removal (K-929): "Removed 1 bill from the list." or "Removed 3 bills from the list." */
export function removedLine(n: number): string {
  return `Removed ${n === 1 ? "1 bill" : `${formatCount(n)} bills`} from the list.`;
}

/** The toast after an undo (K-929): what came back, and how many were already back. */
export function restoredLine(restored: number, skipped: number): string {
  const bills = restored === 1 ? "1 bill" : `${formatCount(restored)} bills`;
  if (restored === 0) return skipped > 0 ? "Those bills are already back on the list." : "Nothing was restored.";
  return skipped > 0 ? `Restored ${bills}. ${formatCount(skipped)} already back.` : `Restored ${bills}.`;
}
