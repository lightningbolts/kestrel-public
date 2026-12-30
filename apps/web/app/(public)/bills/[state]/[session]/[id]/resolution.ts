// A bill's classifications, read only when a page needs to know whether it is a one-chamber
// resolution (K-603). `core.bills.classification` is not on the shared BillDetail row, so this is
// a small public read of its own rather than a change to the normalizer's row shape.
import type { ClientBase } from "pg";
import { perRequest } from "@/lib/requestCache";
import { billTag, sharedRead } from "@/lib/cache";
import { isSimpleResolution } from "@/lib/stages";

/** The Open Civic Data classifications of one bill: "bill", "resolution", "joint resolution", ... */
export const billClassification = perRequest(async (billId: string): Promise<string[]> => {
  if (!billId) return [];
  return sharedRead(
    ["bill-classification", billId],
    (client) => readClassification(client, billId),
    { tags: [billTag(billId)] },
  );
});

export async function readClassification(client: ClientBase, billId: string): Promise<string[]> {
  const { rows } = await client.query<{ classification: string[] }>(
    "select classification from core.bills where id = $1",
    [billId],
  );
  return rows[0]?.classification ?? [];
}

/** True when the bill is a simple (one-chamber) resolution, whose own chamber's passage is final. */
export async function billIsSimpleResolution(billId: string): Promise<boolean> {
  return isSimpleResolution(await billClassification(billId));
}
