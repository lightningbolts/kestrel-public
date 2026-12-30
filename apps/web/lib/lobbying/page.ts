// Shared reads for the lobbying log page and its CSV export (K-63): the period and lobbyist a
// request asks for, with safe defaults, and the L-2 report for them.
import type { WorkspaceTx } from "@/lib/db";
import { listEntries, lobbyists, type LogEntry, type Lobbyist } from "@/lib/data/lobbying";
import { DEFAULT_TIME_ZONE } from "@/lib/format";
import { buildL2, L2_STATE, offersL2, periodOf, type L2Report, type Period } from "@/lib/lobbying/l2";

const UUID = /^[0-9a-f-]{36}$/i;

/** Today's date in Washington's time zone, "2027-02-11" (AGENTS.md rule 7). */
export function todayHere(now = new Date()): string {
  return now.toLocaleDateString("en-CA", { timeZone: DEFAULT_TIME_ZONE });
}

export type LobbyingView = {
  period: Period;
  lobbyists: Lobbyist[];
  lobbyist: Lobbyist;
  entries: LogEntry[];
  report: L2Report;
  /** Whether this workspace is offered the Washington L-2 (decision 0397). */
  offersL2: boolean;
};

/** Whether the workspace tracks any bill, and any Washington bill, on a list it has not archived. */
export async function trackedStates(tx: WorkspaceTx): Promise<{ any: boolean; washington: boolean }> {
  const { rows } = await tx.client.query<{ any: boolean; washington: boolean }>(
    `select exists (select 1 from app.watchlist_items i
                      join app.watchlists w on w.id = i.watchlist_id and w.archived_at is null
                     where i.workspace_id = $1) as any,
            exists (select 1 from app.watchlist_items i
                      join app.watchlists w on w.id = i.watchlist_id and w.archived_at is null
                      join core.bills b on b.id = i.bill_id
                      join core.jurisdictions j on j.id = b.jurisdiction_id
                     where i.workspace_id = $1 and j.abbr = $2) as washington`,
    [tx.ws.id, L2_STATE],
  );
  return rows[0] ?? { any: false, washington: false };
}

/**
 * The view for `?period=YYYY-MM&lobbyist=<user id>`. The period defaults to this month, and the
 * lobbyist to the signed-in member when they are not a guest.
 */
export async function lobbyingView(
  tx: WorkspaceTx,
  ask: { period?: string; lobbyist?: string },
  now = new Date(),
): Promise<LobbyingView> {
  const period = periodOf(ask.period) ?? periodOf(todayHere(now).slice(0, 7))!;
  const list = await lobbyists(tx);
  const lobbyist =
    (ask.lobbyist && UUID.test(ask.lobbyist) ? list.find((l) => l.userId === ask.lobbyist) : undefined) ??
    list.find((l) => l.userId === tx.ws.userId) ??
    list[0]!;
  const entries = await listEntries(tx, period, lobbyist.userId);
  return {
    period,
    lobbyists: list,
    lobbyist,
    entries,
    report: buildL2(entries, period),
    offersL2: offersL2(await trackedStates(tx)),
  };
}
