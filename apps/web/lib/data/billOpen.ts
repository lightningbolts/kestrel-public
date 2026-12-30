// A signed-in reader's saved choice of how a click on a bill opens it (K-164, decision 0222).
// Both run as the user, so users_read and users_self limit them to the reader's own row.
import { asUser, type TxOptions } from "@/lib/db";
import { parseBillOpen, type BillOpen } from "@/lib/billOpen";

/** The saved choice, or the default when the row is missing. */
export async function savedBillOpen(userId: string, options: TxOptions = {}): Promise<BillOpen> {
  return asUser(
    userId,
    async (_db, client) => {
      const r = await client.query<{ bill_open: string }>("select bill_open from app.users where id = $1", [userId]);
      return parseBillOpen(r.rows[0]?.bill_open);
    },
    { ...options, readOnly: true },
  );
}

/** Save the choice on the reader's own row. Returns false when no row was changed. */
export async function saveBillOpen(userId: string, value: BillOpen, options: TxOptions = {}): Promise<boolean> {
  return asUser(
    userId,
    async (_db, client) => {
      const r = await client.query("update app.users set bill_open = $2 where id = $1", [userId, value]);
      return (r.rowCount ?? 0) > 0;
    },
    options,
  );
}
