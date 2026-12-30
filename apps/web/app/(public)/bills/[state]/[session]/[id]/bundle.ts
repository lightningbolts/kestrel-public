// The public bill page's shared reads, kept together in one cache entry (K-935, decision 0836).
// A first visit used to wait on about five cache lookups in a row (each a trip to R2), then on some
// fifty queries, one round trip each. Here it waits on the bill's id and this entry, and a miss
// reads everything on one pipelined connection. The page still asks for each read by its own name:
// shareInRequest hands it the value, and a read missing here is simply read as before.
import type { ClientBase } from "pg";
import { billTag, publicConnection, shareInRequest, sharedRead, type PublicConnection } from "@/lib/cache";
import { isBillRoute, sessionParam } from "@/lib/billRoute";
import { billGraph } from "@/lib/data/billGraph";
import { policySpread } from "@/lib/data/compare";
import {
  billIdKey,
  loadBillId,
  readBill,
  readBillFiscal,
  readBillMachineText,
  readBillSignIns,
  readBillVersions,
  readVotePage,
} from "@/lib/data/pageLoads";
import { billStatutes } from "@/lib/data/statutes";
import { perRequest, requestContext } from "@/lib/requestCache";
import { together } from "@/lib/together";
import { readClassification } from "./resolution";
import { readSections } from "./sections";
import { latestFloorRollCall, newestWithText } from "./picks";

type Entry = readonly [key: readonly string[], value: unknown];

/**
 * An entry that is no read: when the entry was read. The workspace bill page marks a bill seen only
 * up to what it shows (K-945), so it needs to know how old this entry is.
 */
export const READ_AT_KEY = "bill-page-read-at";

/** Every read of the page that depends on the bill alone, each under the key its loader uses. */
export async function readBillPage(client: ClientBase, billId: string): Promise<Entry[] | null> {
  const readAt = new Date().toISOString();
  const bill = readBill(client, billId);
  const versions = readBillVersions(client, billId);
  const [shared, textData, classification, machine, spread, fiscal, signIns, graph, afterVersions, vote] = await together([
    bill,
    versions,
    readClassification(client, billId),
    readBillMachineText(client, billId),
    policySpread(client, billId),
    readBillFiscal(client, billId),
    readBillSignIns(client, billId),
    billGraph(client, billId),
    versions.then(async (v): Promise<Entry[]> => {
      const latest = v.versions[v.versions.length - 1];
      const text = newestWithText(v.versions);
      const [statutes, sections] = await together([
        latest ? billStatutes(client, billId, latest.id) : null,
        text ? readSections(client, text.id) : null,
      ]);
      return [
        ...(latest ? [[["bill-statutes", billId, latest.id], statutes] as const] : []),
        ...(text ? [[["bill-section-heads", billId, text.id], sections] as const] : []),
      ];
    }),
    bill.then(async (b): Promise<Entry[]> => {
      const rollCall = b ? latestFloorRollCall(b.votes.votes) : null;
      return rollCall ? [[["vote-page-3", rollCall.id.toLowerCase()], await readVotePage(client, rollCall.id)]] : [];
    }),
  ]);
  if (!shared) return null;
  return [
    [[READ_AT_KEY, billId], readAt],
    [["bill", billId], shared],
    [["bill-versions", billId], textData],
    [["bill-classification", billId], classification],
    [["bill-machine-text", billId], machine],
    [["policy-spread", billId], spread],
    [["bill-fiscal", billId], fiscal],
    [["bill-sign-ins", billId], signIns],
    [["bill-graph", billId], graph],
    ...afterVersions,
    ...vote,
  ];
}

/**
 * Hold this bill's entry for the request: the lookup, or on a miss the read on `on`. Null when the
 * bill does not exist. Shared by the public page and the workspace page (K-945).
 */
export async function holdEntry(billId: string, on?: PublicConnection): Promise<Entry[] | null> {
  // A vote on the bill changes the bill's own tag too: a purge names both for every event.
  const entries = await sharedRead(["bill-page-1", billId], (client) => readBillPage(client, billId), {
    tags: [billTag(billId)],
    on,
  });
  if (entries) shareInRequest(entries);
  return entries;
}

/**
 * Hold the page's shared reads for this request, before the page asks for them one by one. Never
 * throws: when it fails, each read runs on its own, and one that the page can do without (the
 * vote's seats) still costs only itself. Nothing to hold outside a Worker request.
 */
export const holdBillPage = perRequest(async (state: string, rawSession: string, id: string): Promise<void> => {
  const session = sessionParam(rawSession);
  if (!requestContext() || !isBillRoute(state, session, id)) return;
  // One connection for the id and the page, opened only if one of them misses.
  const on = publicConnection({ pipeline: true });
  try {
    const billId = await loadBillId(state, rawSession, id, on);
    shareInRequest([[billIdKey(state, session, id), billId]]);
    if (!billId) return;
    await holdEntry(billId, on);
  } catch (error) {
    console.warn("bill page: reading each part on its own", error);
  } finally {
    await on.close();
  }
});
